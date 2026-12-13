"""Auto-setup for the local LLM (llama-server + Qwen3-0.6B model).

run.bat calls this before launching the coach: if the model file sits in the
coach folder, make sure llama-server exists (download llama.cpp once if
needed), start it in its own window, and wait until /health answers.

Anything that fails here only degrades the coach to MetaTFT-only mode —
setup_llm() never raises and never blocks the coach from opening.

Stdlib only, so run.bat can call it before any pip install.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from . import __version__

MODEL_FILENAME = "tft-qwen3-0.6b-q8_0.gguf"
EXPECTED_MODEL_SIZE = 639447008  # bytes, ~610 MB (fork itslong1501/LLM_TFT)
EXPECTED_MODEL_SHA256 = "3fdf0cc117b2644cb19e5b31a457c4eb8ce48571a06be2328fdb4266fa33dca1"
# A real model is ~610 MB. Anything far smaller is a truncated download —
# most commonly the 134-byte Git LFS pointer you get from a raw.githubusercontent
# link (see README, "Chay llama-server"). Refuse it instead of letting
# llama-server fail to load it.
MIN_MODEL_SIZE = 100_000_000

DEFAULT_SERVER_URL = "http://127.0.0.1:8080"
DEFAULT_CTX_SIZE = 4096
SERVER_WAIT_TIMEOUT = 90  # seconds; loading a 610 MB model on CPU takes 10-30 s

GITHUB_API_RELEASES = (
    "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10"
)
# NOTE: /releases/latest is NOT usable — it currently points at a versioned
# release (v1.1.1) whose only asset is nightly-tag.txt. The binary builds
# live on the bNNNN tags (e.g. b13171), so scan the release list instead.
CPU_ASSET_RE = re.compile(r"^llama-.*-bin-win-cpu-x64\.zip$")
USER_AGENT = f"tft-vn-coach-setup/{__version__}"

MODEL_DOWNLOAD_URL = (
    "https://media.githubusercontent.com/media/itslong1501/LLM_TFT/main/"
    "gguf/tft-qwen3-0.6b-q8_0.gguf"
)
LLAMA_RELEASES_URL = "https://github.com/ggml-org/llama.cpp/releases"


def find_model(folder: Path) -> Path | None:
    """Locate the model: exact name in folder, then models/, then any *.gguf."""
    folder = Path(folder)
    exact = folder / MODEL_FILENAME
    if exact.is_file():
        return exact
    sub = folder / "models" / MODEL_FILENAME
    if sub.is_file():
        return sub
    ggufs = sorted(p for p in folder.glob("*.gguf") if p.is_file())
    return ggufs[0] if ggufs else None


def find_llama_server(folder: Path) -> Path | None:
    """Locate llama-server.exe: folder root, then llama/, then bin/."""
    folder = Path(folder)
    for cand in (
        folder / "llama-server.exe",
        folder / "llama" / "llama-server.exe",
        folder / "bin" / "llama-server.exe",
    ):
        if cand.is_file():
            return cand
    return None


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_model(
    path: Path,
    expected_sha256: str = EXPECTED_MODEL_SHA256,
    min_size: int = MIN_MODEL_SIZE,
) -> str | None:
    """Return an error message if the model file is unusable, else None."""
    path = Path(path)
    if not path.is_file():
        return "không tìm thấy file model"
    size = path.stat().st_size
    if size < min_size:
        return (
            f"file chỉ có {size:,} byte — đây có vẻ là file pointer Git LFS "
            f"(134 byte) hoặc file tải dở, không phải model thật "
            f"(cần ~{EXPECTED_MODEL_SIZE:,} byte ≈ 610 MB)"
        )
    actual = _sha256_file(path)
    if actual.lower() != expected_sha256.lower():
        return (
            "SHA-256 không khớp (file có thể bị lỗi khi tải). "
            f"Kỳ vọng {expected_sha256[:12]}…, nhận được {actual[:12]}…"
        )
    return None


def pick_cpu_asset(releases: list) -> tuple[str, str] | None:
    """First llama-*-bin-win-cpu-x64.zip asset across releases (newest first)."""
    for rel in releases or []:
        for asset in rel.get("assets") or []:
            name = asset.get("name") or ""
            url = asset.get("browser_download_url") or ""
            if CPU_ASSET_RE.match(name) and url:
                return name, url
    return None


def latest_cpu_release(timeout: int = 20) -> tuple[str, str] | None:
    """Newest llama.cpp Windows CPU build (name, download URL), or None."""
    try:
        req = urllib.request.Request(
            GITHUB_API_RELEASES,
            headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            releases = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    if not isinstance(releases, list):
        return None
    return pick_cpu_asset(releases)


def download_and_extract(url: str, dest_dir: Path, timeout: int = 300) -> Path | None:
    """Download a llama.cpp zip from `url`, extract into `dest_dir`.

    Returns the extracted llama-server.exe path, or None on any failure.
    A partial download is removed so a later run retries cleanly.
    """
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    zip_path = dest_dir / "llama.cpp.zip"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(
            zip_path, "wb"
        ) as out:
            for chunk in iter(lambda: resp.read(1024 * 1024), b""):
                out.write(chunk)
        dest_resolved = dest_dir.resolve()
        with zipfile.ZipFile(zip_path) as zf:
            # Zip-slip guard: refuse archives containing entries that escape dest_dir.
            for info in zf.infolist():
                target = (dest_resolved / info.filename).resolve()
                if target != dest_resolved and dest_resolved not in target.parents:
                    raise ValueError(f"Unsafe zip member path: {info.filename}")
            zf.extractall(dest_dir)
    except Exception:
        try:
            zip_path.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    try:
        zip_path.unlink(missing_ok=True)
    except OSError:
        pass
    exe = dest_dir / "llama-server.exe"
    if exe.is_file():
        return exe
    nested = sorted(p for p in dest_dir.rglob("llama-server.exe") if p.is_file())
    return nested[0] if nested else None


def download_llama_server(folder: Path) -> Path | None:
    """Fetch the newest llama.cpp Windows CPU build into folder/llama/."""
    asset = latest_cpu_release()
    if asset is None:
        return None
    _name, url = asset
    return download_and_extract(url, Path(folder) / "llama")


def server_running(server_url: str, timeout: float = 2) -> bool:
    """True when GET {server_url}/health answers HTTP 200."""
    try:
        req = urllib.request.Request(
            server_url.rstrip("/") + "/health",
            headers={"User-Agent": USER_AGENT},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def wait_for_server(
    server_url: str, timeout: float = SERVER_WAIT_TIMEOUT, interval: float = 2
) -> bool:
    """Poll /health until it answers or `timeout` seconds pass."""
    deadline = time.monotonic() + timeout
    while True:
        if server_running(server_url):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)


def build_server_command(
    exe: Path,
    model: Path,
    host: str = "127.0.0.1",
    port: int = 8080,
    ctx_size: int = DEFAULT_CTX_SIZE,
) -> list[str]:
    return [
        str(exe),
        "-m",
        str(model),
        "--host",
        host,
        "--port",
        str(port),
        "--ctx-size",
        str(ctx_size),
    ]


def _popen_kwargs() -> dict:
    # Own console window on Windows so the user can see/close the server.
    # CREATE_NEW_CONSOLE exists only on Windows; plain Popen elsewhere.
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_CONSOLE}
    return {}


def start_server(
    exe: Path,
    model: Path,
    log_path: Path,
    host: str = "127.0.0.1",
    port: int = 8080,
    ctx_size: int = DEFAULT_CTX_SIZE,
) -> subprocess.Popen | None:
    """Start llama-server detached (own window on Windows), logging to log_path."""
    cmd = build_server_command(exe, model, host=host, port=port, ctx_size=ctx_size)
    try:
        with open(log_path, "a", encoding="utf-8", errors="replace") as log:
            proc = subprocess.Popen(
                cmd,
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=str(Path(exe).parent),
                **_popen_kwargs(),
            )
        return proc
    except OSError:
        return None


def setup_llm(
    folder: Path | str,
    server_url: str = DEFAULT_SERVER_URL,
    ctx_size: int = DEFAULT_CTX_SIZE,
) -> int:
    """Ensure a local llama-server is up when the model is present.

    Always returns 0 — every failure path degrades to MetaTFT-only mode
    and lets run.bat continue to the coach.
    """
    folder = Path(folder)
    parsed = urllib.parse.urlparse(server_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8080
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(f"[LLM] Server {server_url} không phải localhost — bỏ qua auto-setup.")
        return 0

    if server_running(server_url):
        print(f"[LLM] llama-server đã chạy sẵn tại {server_url} — dùng luôn, không khởi động thêm.")
        return 0

    model = find_model(folder)
    if model is None:
        print("[LLM] Chưa có model trong thư mục coach — chạy chế độ MetaTFT (không LLM).")
        print(f"      Muốn dùng LLM: tải file {MODEL_FILENAME} (610 MB) rồi bỏ vào cùng thư mục với run.bat.")
        print(f"      Link tải: {MODEL_DOWNLOAD_URL}")
        print(f"      Kiểm tra sau khi tải: SHA-256 = {EXPECTED_MODEL_SHA256}")
        return 0

    error = validate_model(model)
    if error is not None:
        print(f"[LLM] File model không dùng được: {error} — chạy chế độ MetaTFT.")
        print("      Tải lại model theo link trong README mục 'Chạy llama-server' rồi chạy lại run.bat.")
        return 0

    exe = find_llama_server(folder)
    if exe is None:
        print("[LLM] Chưa có llama-server — đang tải bản Windows CPU mới nhất (~25 MB, lần đầu cần mạng)...")
        exe = download_llama_server(folder)
        if exe is None:
            print("[LLM] Không tải được llama-server — chạy chế độ MetaTFT.")
            print(f"      Tải tay: {LLAMA_RELEASES_URL} (file llama-*-bin-win-cpu-x64.zip),")
            print("      giải nén vào thư mục llama\\ rồi chạy lại run.bat.")
            return 0
        print("[LLM] Đã tải llama-server về thư mục llama\\.")

    print("[LLM] Đang khởi động llama-server (model 610 MB, có thể mất 10-30 giây)...")
    proc = start_server(exe, model, folder / "llm_server.log", host=host, port=port, ctx_size=ctx_size)
    if proc is None:
        print("[LLM] Không khởi động được llama-server — chạy chế độ MetaTFT.")
        print("      Xem llm_server.log, hoặc chạy tay theo README mục 'Chạy llama-server'.")
        return 0
    if wait_for_server(server_url):
        print(f"[LLM] llama-server đã sẵn sàng tại {server_url} — chế độ kết hợp LLM + MetaTFT.")
    else:
        print("[LLM] llama-server chưa trả lời sau 90 giây — coach vẫn mở ở chế độ MetaTFT.")
        print("      (Cửa sổ 'TFT Coach - LLM Server' vẫn đang chạy — đợi thêm rồi bấm F9 lại,")
        print("       hoặc tắt nó bằng stop_llm.bat; xem chi tiết trong llm_server.log.)")
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    folder = Path(__file__).resolve().parent.parent
    return setup_llm(folder)


if __name__ == "__main__":
    raise SystemExit(main())
