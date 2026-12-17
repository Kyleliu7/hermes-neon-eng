"""Stdio MCP server giving Hermes a `view_image` tool for task-container images.

Hermes v0.22.2 cannot show a model pixels returned by a tool: it turns an MCP
`ImageContent` block into a `MEDIA:<path>` text tag, Chat Completions tool
results are text only, and its own `vision_analyze` reads files on the host, not
in the task container. So `view_image` reads the image through the local relay
(`TASK_RELAY_URL`), preparing PDFs and large or cropped images inside the task
container where possible, asks the multimodal model through the
gateway's Chat Completions endpoint, and returns that model's text answer. With
`VISION_NATIVE_IMAGE=1` the image block is returned too, for clients that render
it. Serve-side Pillow handles image preparation when task-side Pillow is absent.
"""

from __future__ import annotations

import base64
from concurrent import futures
import io
import json
import os
import posixpath
import shlex
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.request
import uuid

MAX_IMAGE = 2_000_000
MAX_REPLY = 30_000
MAX_DIM = 2400
PDF_DPI = 150
MODEL_TIMEOUT_SEC = 240
# Output cap per side call. Thinking tokens can count against it, so it leaves
# room above the visible answer.
MODEL_MAX_TOKENS = 4096
# Waits before retrying a rate limit or overload, inside MODEL_TIMEOUT_SEC.
RETRY_BACKOFF_SEC = (2, 6)
PREP_TIMEOUT_SEC = 40
IMAGE_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)
DEFAULT_QUESTION = (
    "Describe this image in full engineering detail: title block, views and"
    " their orientation, every dimension, label, note, table and coordinate."
)
GUIDE = (
    "You are the eyes of an engineer who cannot see this image. Answer from the"
    " image only. Transcribe numbers, units, labels and symbols exactly as"
    " drawn, say 'illegible' for anything you cannot read instead of guessing,"
    " and state positions (left/right, top/bottom, relative to named features)"
    " precisely."
)
# the relay is local: skip any HTTP proxy
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_out = threading.Lock()

TOOLS = [{
    "name": "view_image",
    "description": (
        "Look at an image or PDF page in the task container (png, jpeg, gif,"
        " webp; pdf with `page`) and get a precise answer to `question` from a"
        " multimodal model. Use it for engineering drawings, plans, sections,"
        " scanned sheets, charts and rendered PDF pages instead of decoding"
        " them as text or ASCII art. Ask specific questions (dimensions,"
        " labels, coordinates, what is next to what); for small print, call it"
        " again with `crop` set to the region of interest."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "container file path"},
            "question": {
                "type": "string",
                "description": "what to look for or read in the image",
            },
            "crop": {
                "type": "array",
                "items": {"type": "number"},
                "description": (
                    "optional [x0, y0, x1, y1] as fractions 0-1 of the image"
                    " (0,0 top-left); the region is enlarged"
                ),
            },
            "page": {
                "type": "integer",
                "description": "PDF page number, from 1 (PDF files only)",
            },
        },
        "required": ["path"],
    },
}]


def detect_mime(data: bytes) -> str | None:
  """Returns the image MIME type of `data` by its magic bytes, or None."""
  for magic, mime in IMAGE_MAGIC:
    if data.startswith(magic):
      return mime
  if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
    return "image/webp"
  return None


def resolve(path: str) -> str:
  """Resolves `path` against the task workdir to a normalized container path."""
  workdir = os.environ.get("TASK_WORKDIR", "/")
  path = str(path or "").strip()
  return posixpath.normpath(
      path if path.startswith("/") else posixpath.join(workdir, path)
  )


def relay(route: str, **fields: Any) -> dict[str, Any]:
  """Posts a JSON request to the local task relay."""
  request = urllib.request.Request(
      f"{os.environ['TASK_RELAY_URL']}/{route}",
      data=json.dumps(fields).encode(),
      method="POST",
      headers={"Content-Type": "application/json"},
  )
  with OPENER.open(request, timeout=PREP_TIMEOUT_SEC + 5) as response:
    return json.loads(response.read())


def read_bytes(path: str) -> bytes:
  """Reads a container file through the relay; raises ValueError on failure."""
  got = relay("read_file", path=path)
  if not got.get("ok"):
    raise ValueError(got.get("error") or f"could not read {path}")
  if got.get("truncated"):
    raise ValueError(
        f"{path} is {got.get('size')} bytes, over the 10 MB a read returns;"
        " downscale or crop it with shell first"
    )
  return base64.b64decode(got["content_b64"])


def run_in_container(command: str, timeout: int = PREP_TIMEOUT_SEC) -> tuple[int, str]:
  """Runs a shell command in the task container; returns (exit code, output)."""
  got = relay("exec", command=command, timeout_sec=timeout)
  code = 1 if got.get("timed_out") else int(got.get("exit_code", 1))
  return code, str(got.get("output") or got.get("error") or "")


def valid_crop(crop: Any) -> list[float] | None:
  """Returns `crop` as four fractions with x0<x1 and y0<y1, or None."""
  try:
    box = [float(v) for v in crop]
  except (TypeError, ValueError):
    return None
  if len(box) != 4 or not all(0 <= v <= 1 for v in box):
    return None
  if box[0] >= box[2] or box[1] >= box[3]:
    return None
  return box


# Runs against the original file in the task container before any relay read.
PREPARE_SCRIPT = r'''
import json, os, shutil, subprocess, sys

src, dst, box, page, maxdim, maxbytes, dpi = json.loads(sys.argv[1])
with open(src, "rb") as fh:
  pdf = fh.read(5) == b"%PDF-"
if pdf or page is not None or src.lower().endswith(".pdf"):
  page = page or 1
  if shutil.which("pdftoppm"):
    subprocess.run(["pdftoppm", "-f", str(page), "-l", str(page),
                    "-r", str(dpi), "-png", "-singlefile", src, dst + "-page"],
                   check=True)
  else:
    import fitz
    with fitz.open(src) as doc:
      if page > len(doc):
        raise ValueError("PDF page is out of range")
      doc[page - 1].get_pixmap(dpi=dpi).save(dst + "-page.png")
  src = dst + "-page.png"
try:
  from PIL import Image
except ImportError:
  print("fallback", page or 0)
  sys.exit(0)
im = Image.open(src)
if not page and not box and max(im.size) <= maxdim and os.path.getsize(src) <= maxbytes:
  print("original")
else:
  if box:
    w, h = im.size
    left, top = int(box[0] * w), int(box[1] * h)
    im = im.crop((left, top, max(int(box[2] * w), left + 1),
                  max(int(box[3] * h), top + 1)))
  if im.mode not in ("RGB", "RGBA", "L"):
    im = im.convert("RGB")
  w, h = im.size
  scale = min(maxdim / max(w, h), 4.0 if box else 1.0)
  if scale != 1:
    im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
  while True:
    im.save(dst + ".png", "PNG")
    if os.path.getsize(dst + ".png") <= maxbytes:
      break
    w, h = im.size
    im = im.resize((max(1, w * 3 // 4), max(1, h * 3 // 4)), Image.LANCZOS)
  print("prepared", page or 0)
'''


def prepare_on_serve(data: bytes, box: list[float] | None) -> bytes:
  """Crops and resizes a relayed image to a PNG within the model's byte limit."""
  from PIL import Image

  with Image.open(io.BytesIO(data)) as source:
    im = source
    if box:
      w, h = im.size
      left, top = int(box[0] * w), int(box[1] * h)
      im = im.crop((left, top, max(int(box[2] * w), left + 1),
                    max(int(box[3] * h), top + 1)))
    if im.mode not in ("RGB", "RGBA", "L"):
      im = im.convert("RGB")
    w, h = im.size
    scale = min(MAX_DIM / max(w, h), 4.0 if box else 1.0)
    if scale != 1:
      im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
    while True:
      with io.BytesIO() as output:
        im.save(output, "PNG")
        if output.tell() <= MAX_IMAGE:
          return output.getvalue()
      w, h = im.size
      im = im.resize((max(1, w * 3 // 4), max(1, h * 3 // 4)), Image.LANCZOS)


def prepare_image(
    path: str, box: list[float] | None, page: int | None
) -> tuple[bytes, str]:
  """Transfers the original small image or one compact container-rendered PNG."""
  stem = f"/tmp/.vi-{uuid.uuid4().hex}"
  args = json.dumps([path, stem, box, page, MAX_DIM, MAX_IMAGE, PDF_DPI])
  try:
    code, output = run_in_container(
        f"python3 -c {shlex.quote(PREPARE_SCRIPT)} {shlex.quote(args)}"
    )
    lines = output.strip().splitlines()
    decision = lines[-1] if lines else ""
    if code != 0:
      raise ValueError(f"could not prepare {path}: {output.strip()[-400:]}")
    if decision == "original":
      return read_bytes(path), path
    kind, _, number = decision.partition(" ")
    if kind not in ("prepared", "fallback") or not number.isdecimal():
      raise ValueError(f"could not prepare {path}: missing transfer decision")
    label = f"{path} page {number}" if number != "0" else path
    if box:
      label += " (cropped)"
    if kind == "fallback":
      source = f"{stem}-page.png" if number != "0" else path
      return prepare_on_serve(read_bytes(source), box), label
    data = read_bytes(f"{stem}.png")
    if detect_mime(data) != "image/png":
      raise ValueError("container did not produce a PNG")
    return data, label
  finally:
    try:
      run_in_container(f"rm -f {stem}.png {stem}-page.png", 5)
    except Exception:  # pylint: disable=broad-exception-caught
      pass


def ask_model(data: bytes, mime: str, question: str) -> str:
  """Asks the multimodal model about the image over Chat Completions."""
  base = os.environ.get("VISION_BASE_URL", "").rstrip("/")
  model = os.environ.get("MODEL_NAME", "")
  if not base or not model:
    raise ValueError("no vision model is configured (VISION_BASE_URL/MODEL_NAME)")
  body = {
      "model": model,
      "messages": [{
          "role": "user",
          "content": [
              {"type": "text", "text": f"{GUIDE}\n\nQuestion: {question}"},
              {
                  "type": "image_url",
                  "image_url": {
                      "url": f"data:{mime};base64,"
                      + base64.b64encode(data).decode()
                  },
              },
          ],
      }],
  }
  limit = "max_tokens"
  body[limit] = MODEL_MAX_TOKENS
  request = urllib.request.Request(
      f"{base}/chat/completions",
      data=json.dumps(body).encode(),
      method="POST",
      headers={
          "Content-Type": "application/json",
          "Authorization": f"Bearer {os.environ.get('VISION_API_KEY', '')}",
      },
  )
  deadline = time.monotonic() + MODEL_TIMEOUT_SEC
  timeout = MODEL_TIMEOUT_SEC
  waits = list(RETRY_BACKOFF_SEC)
  while True:
    try:
      with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read())
      break
    except urllib.error.HTTPError as exc:
      # Some endpoints refuse this name for the output limit and take the other.
      if (exc.code == 400 and limit == "max_tokens" and exc.fp
          and b"max_tokens" in exc.read(2000)):
        del body[limit]
        limit = "max_completion_tokens"
        body[limit] = MODEL_MAX_TOKENS
        request.data = json.dumps(body).encode()
      elif (exc.code in (429, 503) and waits
            and deadline - time.monotonic() > waits[0]):
        time.sleep(waits.pop(0))
      else:
        raise ValueError(f"vision model HTTP {exc.code}") from exc
      timeout = max(1, deadline - time.monotonic())
  try:
    content = payload["choices"][0]["message"]["content"]
    if isinstance(content, list):
      content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
  except (KeyError, IndexError, TypeError) as exc:
    raise ValueError("malformed vision model response") from exc
  if not isinstance(content, str) or not content.strip():
    raise ValueError("the vision model returned no usable text")
  return content.strip()


def text(message: str) -> list[dict[str, Any]]:
  """Wraps `message` in an MCP text content list."""
  return [{"type": "text", "text": message}]


def view_image(
    path: str,
    question: str = "",
    crop: Any = None,
    page: Any = None,
) -> list[dict[str, Any]]:
  """Reads an image (or PDF page) from the container and describes it.

  Args:
    path: Container path of a png, jpeg, gif, webp or pdf file.
    question: What to look for; a generic engineering description by default.
    crop: Optional `[x0, y0, x1, y1]` fractions of the image to enlarge.
    page: PDF page number from 1 (PDF files only).

  Raises on failure so the MCP dispatcher can return a tool error.
  """
  if not str(path or "").strip():
    raise ValueError("path is required")
  path = resolve(path)
  box = valid_crop(crop) if crop not in (None, [], "") else None
  if crop not in (None, [], "") and box is None:
    raise ValueError("crop must be [x0, y0, x1, y1] as fractions 0-1 with x0<x1, y0<y1")
  if page is not None and (type(page) is not int or page < 1):
    raise ValueError("page must be an integer starting at 1")
  data, label = prepare_image(path, box, page)
  mime = detect_mime(data)
  if mime is None or len(data) > MAX_IMAGE:
    raise ValueError(f"{path}: unsupported image or over the {MAX_IMAGE}-byte limit")
  prompt = str(question or "").strip() or DEFAULT_QUESTION
  header = f"[{label}: {mime}, {len(data)} bytes]"
  answer = ask_model(data, mime, prompt)
  if len(answer) > MAX_REPLY:
    answer = answer[:MAX_REPLY] + "\n[... reply cut ...]"
  blocks = text(f"{header}\n{answer}")
  if os.environ.get("VISION_NATIVE_IMAGE") == "1":
    blocks.insert(
        0,
        {
            "type": "image",
            "data": base64.b64encode(data).decode(),
            "mimeType": mime,
        },
    )
  return blocks


HANDLERS = {"view_image": view_image}


def send(message: dict[str, Any]) -> None:
  """Writes one JSON-RPC message line to stdout."""
  with _out:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def call(rid: Any, params: dict[str, Any]) -> None:
  """Runs a `tools/call` request and sends its response; never raises."""
  name, args = params.get("name"), params.get("arguments") or {}
  try:
    if name not in HANDLERS:
      raise ValueError(f"unknown tool {name}")
    result = {"content": HANDLERS[name](**args), "isError": False}
  except Exception as exc:  # pylint: disable=broad-exception-caught
    message = (
        str(exc) if isinstance(exc, ValueError) else f"{type(exc).__name__}: {exc}"
    )
    result = {"content": text(f"error: {message}"), "isError": True}
  send({"jsonrpc": "2.0", "id": rid, "result": result})


def handle(pool: futures.ThreadPoolExecutor, req: Any) -> None:
  """Dispatches one JSON-RPC message."""
  if not isinstance(req, dict):
    send({
        "jsonrpc": "2.0", "id": None,
        "error": {"code": -32600, "message": "invalid request"},
    })
    return
  rid, method = req.get("id"), req.get("method")
  if rid is None:
    return
  params = req.get("params") if isinstance(req.get("params"), dict) else {}
  if method == "initialize":
    send({
        "jsonrpc": "2.0", "id": rid,
        "result": {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "vision", "version": "1"},
        },
    })
  elif method == "tools/list":
    send({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}})
  elif method == "tools/call":
    pool.submit(call, rid, params)
  elif method == "ping":
    send({"jsonrpc": "2.0", "id": rid, "result": {}})
  else:
    send({
        "jsonrpc": "2.0", "id": rid,
        "error": {"code": -32601, "message": f"unknown method {method}"},
    })


def main() -> None:
  """Reads JSON-RPC lines from stdin and dispatches them until EOF."""
  pool = futures.ThreadPoolExecutor(2)
  for line in sys.stdin:
    if not line.strip():
      continue
    try:
      msg = json.loads(line)
    except ValueError:
      send({
          "jsonrpc": "2.0", "id": None,
          "error": {"code": -32700, "message": "parse error"},
      })
      continue
    for req in msg if isinstance(msg, list) and msg else [msg]:
      handle(pool, req)


if __name__ == "__main__":
  main()
