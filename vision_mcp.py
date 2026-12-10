"""Stdio MCP server giving Hermes a `view_image` tool for task-container images.

Hermes v0.22.2 cannot show a model pixels returned by a tool: it turns an MCP
`ImageContent` block into a `MEDIA:<path>` text tag, Chat Completions tool
results are text only, and its own `vision_analyze` reads files on the host, not
in the task container. So `view_image` reads the image through the local relay
(`TASK_RELAY_URL`), checks it by magic bytes and size, optionally crops, zooms or
renders a PDF page inside the container, asks the multimodal model through the
gateway's Chat Completions endpoint, and returns that model's text answer. With
`VISION_NATIVE_IMAGE=1` the image block is returned too, for clients that render
it. Standard library only; every failure comes back as tool text, never a crash.
"""

from __future__ import annotations

import base64
from concurrent import futures
import json
import os
import posixpath
import shlex
import sys
import threading
from typing import Any
import urllib.request
import uuid

MAX_IMAGE = 8 << 20
MAX_REPLY = 30_000
MAX_DIM = 2400
PDF_DPI = 150
MODEL_TIMEOUT_SEC = 900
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
  with OPENER.open(request, timeout=900) as response:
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


def run_in_container(command: str, timeout: int = 120) -> tuple[int, str]:
  """Runs a shell command in the task container; returns (exit code, output)."""
  got = relay("exec", command=command, timeout_sec=timeout)
  return int(got.get("exit_code", 1)), str(got.get("output") or "")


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


# Runs in the task container: crop (fractions), enlarge small regions, shrink
# oversized pages. Exit 3 when PIL is missing, so the caller keeps the original.
PIL_SCRIPT = r'''
import json, sys
try:
  from PIL import Image
except Exception:
  sys.exit(3)
src, dst, box, maxdim = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), int(sys.argv[4])
im = Image.open(src)
im.load()
if box:
  w, h = im.size
  im = im.crop((int(box[0] * w), int(box[1] * h), max(int(box[2] * w), int(box[0] * w) + 1), max(int(box[3] * h), int(box[1] * h) + 1)))
w, h = im.size
scale = min(maxdim / max(w, h), 4.0 if box else 1.0)
if abs(scale - 1.0) > 0.01:
  im = im.resize((max(int(w * scale), 1), max(int(h * scale), 1)), Image.LANCZOS)
if im.mode not in ("RGB", "RGBA", "L"):
  im = im.convert("RGB")
im.save(dst, "PNG")
'''


def render_pdf_page(path: str, page: int) -> tuple[bytes | None, str]:
  """Renders one PDF page to PNG in the container; returns (bytes, note)."""
  tag = uuid.uuid4().hex[:12]
  stem = f"/tmp/.vi-{tag}"
  quoted, number = shlex.quote(path), max(int(page), 1)
  fitz = (
      "import sys,fitz;d=fitz.open(sys.argv[1]);"
      "p=d[int(sys.argv[2])-1];"
      f"p.get_pixmap(dpi={PDF_DPI}).save(sys.argv[3])"
  )
  command = (
      f"pdftoppm -f {number} -l {number} -r {PDF_DPI} -png -singlefile"
      f" {quoted} {stem} 2>/dev/null || python3 -c {shlex.quote(fitz)}"
      f" {quoted} {number} {stem}.png 2>&1; ls {stem}.png >/dev/null 2>&1"
  )
  try:
    code, output = run_in_container(command, 180)
    if code != 0:
      return None, (
          f"could not render page {number} of {path} (no pdftoppm or PyMuPDF,"
          f" or the page does not exist): {output.strip()[:300]}"
      )
    return read_bytes(f"{stem}.png"), f"{path} page {number}"
  finally:
    try:
      run_in_container(f"rm -f {stem}.png", 30)
    except Exception:  # pylint: disable=broad-exception-caught
      pass


def reshape(
    path: str, data: bytes, box: list[float] | None
) -> tuple[bytes, str]:
  """Crops/zooms or shrinks an image in the container; keeps `data` on failure."""
  oversized = len(data) > MAX_IMAGE
  if box is None and not oversized:
    return data, ""
  tag = uuid.uuid4().hex[:12]
  src, dst, script = f"/tmp/.vi-{tag}-in", f"/tmp/.vi-{tag}.png", f"/tmp/.vi-{tag}.py"
  try:
    relay(
        "write_file", path=src, append=False,
        content_b64=base64.b64encode(data).decode(),
    )
    relay(
        "write_file", path=script, append=False,
        content_b64=base64.b64encode(PIL_SCRIPT.encode()).decode(),
    )
    code, _ = run_in_container(
        f"python3 {script} {src} {dst} {shlex.quote(json.dumps(box))}"
        f" {MAX_DIM}",
        120,
    )
    if code == 0:
      return read_bytes(dst), "cropped and enlarged" if box else "downscaled"
    note = (
        "crop/zoom unavailable (PIL is not installed in the container)"
        if code == 3
        else "crop/zoom failed"
    )
    return data, note
  except Exception as exc:  # pylint: disable=broad-exception-caught
    return data, f"crop/zoom failed: {exc}"
  finally:
    try:
      run_in_container(f"rm -f {src} {dst} {script}", 30)
    except Exception:  # pylint: disable=broad-exception-caught
      pass


def ask_model(data: bytes, mime: str, question: str) -> str:
  """Asks the multimodal model about the image over Chat Completions."""
  base = os.environ.get("VISION_BASE_URL", "").rstrip("/")
  model = os.environ.get("VISION_MODEL", "")
  if not base or not model:
    raise ValueError("no vision model is configured (VISION_BASE_URL/MODEL)")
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
  request = urllib.request.Request(
      f"{base}/chat/completions",
      data=json.dumps(body).encode(),
      method="POST",
      headers={
          "Content-Type": "application/json",
          "Authorization": f"Bearer {os.environ.get('VISION_API_KEY', '')}",
      },
  )
  with urllib.request.urlopen(request, timeout=MODEL_TIMEOUT_SEC) as response:
    payload = json.loads(response.read())
  content = payload["choices"][0]["message"]["content"]
  if isinstance(content, list):
    content = "".join(
        p.get("text", "") for p in content if isinstance(p, dict)
    )
  content = str(content or "").strip()
  if not content:
    raise ValueError("the vision model returned no text")
  return content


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

  Returns:
    MCP content: the model's answer (plus the image when VISION_NATIVE_IMAGE=1),
    or a text explanation of why the file cannot be viewed.
  """
  if not str(path or "").strip():
    return text("error: path is required")
  path = resolve(path)
  box = valid_crop(crop) if crop not in (None, [], "") else None
  if crop not in (None, [], "") and box is None:
    return text(
        "error: crop must be [x0, y0, x1, y1] as fractions 0-1 with x0<x1,"
        " y0<y1"
    )
  data = read_bytes(path)
  label = path
  if data.startswith(b"%PDF-"):
    data, label = render_pdf_page(path, page or 1)
    if data is None:
      return text(f"error: {label}")
  mime = detect_mime(data)
  if mime is None:
    kind = "binary" if b"\x00" in data[:8192] else "text"
    return text(
        f"error: {path} is not a png/jpeg/gif/webp image or PDF ({kind} file,"
        f" {len(data)} bytes); read it with shell or read_file instead"
    )
  notes = []
  if box is not None or len(data) > MAX_IMAGE:
    data, note = reshape(path, data, box)
    mime = detect_mime(data) or mime
    if note:
      notes.append(note)
  if len(data) > MAX_IMAGE:
    return text(
        f"error: {path} is a {len(data)}-byte image, over the"
        f" {MAX_IMAGE >> 20} MB limit, and could not be downscaled"
        f" ({'; '.join(notes) or 'no PIL'}); shrink it with shell first"
    )
  prompt = str(question or "").strip() or DEFAULT_QUESTION
  header = f"[{label}: {mime}, {len(data)} bytes"
  header += f"; {'; '.join(notes)}]" if notes else "]"
  try:
    answer = ask_model(data, mime, prompt)
  except Exception as exc:  # pylint: disable=broad-exception-caught
    return text(
        f"{header}\nerror: the vision model call failed ({exc}); inspect the"
        " image with Python (PIL/numpy) or try again"
    )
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
