"""LINE 단톡방에 올라온 PDF를 자동으로 PC에 저장하는 봇 서버.

동작 순서
1. 로컬에 웹훅 서버를 띄운다 (127.0.0.1:port)
2. cloudflared 임시 터널로 외부 주소를 만들고, 그 주소를 LINE 봇의 Webhook URL로 자동 등록한다
3. 봇이 들어가 있는 방(save_all_chats가 false면 allowed_chats에 있는 방만)에서
   PDF 파일이 올라오면 save_dir/방이름/ 에 저장한다
봇은 방에 메시지를 보내지 않는다 (파일 다운로드와 방 이름 조회만 한다).

외부 패키지 없이 파이썬 표준 라이브러리만 사용한다.
"""

import base64
import collections
import hashlib
import hmac
import json
import logging
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
LOG_PATH = BASE_DIR / "line_pdf_saver.log"

API = "https://api.line.me/v2/bot"
DATA_API = "https://api-data.line.me/v2/bot"
WEBHOOK_PATH = "/callback"

log = logging.getLogger("line-pdf-saver")

_chat_names = {}  # chat_id -> 방 이름 캐시
_reported_unknown = set()  # 미등록 방 안내를 이미 출력한 chat_id
_save_lock = threading.Lock()


# ---------------------------------------------------------------- 설정

class FatalError(Exception):
    """설정을 고쳐야 해결되는 오류. 재시도하지 않고 로그를 남긴 뒤 종료한다."""


def load_config():
    """config.json을 읽는다. 웹훅마다 다시 읽으므로 실행 중에 방을 추가해도 바로 반영된다."""
    if not CONFIG_PATH.exists():
        raise FatalError(f"설정 파일이 없습니다: {CONFIG_PATH}\nconfig.example.json을 config.json으로 복사한 뒤 값을 채워주세요.")
    try:
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise FatalError(f"config.json 형식이 잘못되었습니다 ({e}). 쉼표나 따옴표를 확인해주세요.")
    for key in ("channel_secret", "channel_access_token"):
        if not cfg.get(key) or cfg[key].startswith("여기에"):
            raise FatalError(f"config.json의 '{key}' 값을 채워주세요.")
    cfg.setdefault("save_dir", str(BASE_DIR / "downloads"))
    cfg.setdefault("port", 8000)
    cfg.setdefault("save_all_chats", True)  # True면 봇이 들어가 있는 모든 방의 PDF를 저장 (allowed_chats 무시)
    cfg.setdefault("allowed_chats", [])
    cfg.setdefault("public_url", "")
    return cfg


# ---------------------------------------------------------------- LINE API

def line_request(method, url, token, body=None, timeout=30):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        # LINE이 알려주는 실패 이유(응답 본문)를 오류 메시지에 포함시킨다
        detail = e.read().decode("utf-8", "replace")
        raise urllib.error.HTTPError(e.url, e.code, f"{e.reason} {detail}", e.headers, None) from None


def get_bot_info(token):
    return json.loads(line_request("GET", f"{API}/info", token))


def set_webhook_endpoint(token, endpoint):
    line_request("PUT", f"{API}/channel/webhook/endpoint", token, {"endpoint": endpoint})


def test_webhook_endpoint(token, endpoint):
    result = json.loads(line_request("POST", f"{API}/channel/webhook/test", token, {"endpoint": endpoint}))
    return result.get("success", False), result


def download_content(token, message_id, retries=3):
    url = f"{DATA_API}/message/{message_id}/content"
    for attempt in range(1, retries + 1):
        try:
            return line_request("GET", url, token, timeout=120)
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == retries:
                raise
            log.warning("다운로드 실패, 재시도 %d/%d: %s", attempt, retries, e)
            time.sleep(2 * attempt)


def get_chat_id(source):
    """웹훅 source에서 (chat_id, 종류)를 꺼낸다. 1:1 대화면 (None, 'user')."""
    kind = source.get("type")
    if kind == "group":
        return source["groupId"], kind
    if kind == "room":
        return source["roomId"], kind
    return None, kind


def get_chat_name(token, chat_id, kind):
    if chat_id in _chat_names:
        return _chat_names[chat_id]
    name = None
    if kind == "group":
        try:
            name = json.loads(line_request("GET", f"{API}/group/{chat_id}/summary", token)).get("groupName")
        except urllib.error.URLError as e:
            log.warning("방 이름 조회 실패 (%s): %s", chat_id, e)
    # 여러 명 채팅(room)은 이름 조회 API가 없다
    name = name or f"{kind}_{chat_id[:8]}"
    _chat_names[chat_id] = name
    return name


# ---------------------------------------------------------------- 파일 저장

def sanitize_filename(name):
    # 맥/아이폰에서 보낸 파일은 한글이 자모 분리형(NFD)이라 윈도우 탐색기에서 'ㅅㅡㅌㅡ'처럼 깨져 보인다
    name = unicodedata.normalize("NFC", name)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(". ")
    return name or "untitled"


def unique_path(path):
    """같은 이름의 파일이 있으면 '이름 (1).pdf' 식으로 바꾼다."""
    if not path.exists():
        return path
    for i in range(1, 10000):
        candidate = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"저장할 파일 이름을 정할 수 없습니다: {path}")


def save_pdf(cfg, chat_name, file_name, data):
    folder = Path(cfg["save_dir"]) / sanitize_filename(chat_name)
    folder.mkdir(parents=True, exist_ok=True)
    # 같은 이름의 파일이 동시에 들어와도 서로 덮어쓰지 않도록 이름 결정~저장을 한 번에 하나씩
    with _save_lock:
        target = unique_path(folder / sanitize_filename(file_name))
        tmp = target.with_name(target.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(target)
    return target


# ---------------------------------------------------------------- 이벤트 처리

def report_unknown_chat(chat_id, chat_name, reason):
    if chat_id in _reported_unknown:
        return
    _reported_unknown.add(chat_id)
    log.info(
        "[미등록 방] %s - %s\n"
        "    방 ID: %s\n"
        "    이 방의 PDF를 저장하려면 config.json의 allowed_chats에 위 ID를 추가하세요. (재시작 필요 없음)",
        chat_name, reason, chat_id,
    )


def handle_event(cfg, event):
    token = cfg["channel_access_token"]
    chat_id, kind = get_chat_id(event.get("source", {}))
    if chat_id is None:
        return  # 1:1 대화는 무시

    allowed = cfg["save_all_chats"] or chat_id in cfg["allowed_chats"]
    etype = event.get("type")

    if etype == "join":
        chat_name = get_chat_name(token, chat_id, kind)
        if allowed:
            log.info("봇이 방에 참여했습니다: %s (이제 이 방의 PDF를 저장합니다)", chat_name)
        else:
            report_unknown_chat(chat_id, chat_name, "봇이 이 방에 초대되었습니다")
        return

    if etype == "leave":
        log.info(
            "봇이 방에서 나갔습니다 (방 ID: %s)\n"
            "    초대하자마자 나갔다면 LINE 공식 계정 설정에서 '그룹·여러 명 채팅 참여 허용'이 꺼져 있는 것입니다.",
            chat_id,
        )
        return

    if etype != "message":
        return

    message = event.get("message", {})
    if not allowed:
        report_unknown_chat(chat_id, get_chat_name(token, chat_id, kind), "이 방에서 메시지가 왔습니다")
        return
    if message.get("type") != "file":
        return

    file_name = message.get("fileName", "")
    if not file_name.lower().endswith(".pdf"):
        return

    chat_name = get_chat_name(token, chat_id, kind)
    log.info("[%s] PDF 감지: %s (%s bytes)", chat_name, file_name, message.get("fileSize", "?"))
    data = download_content(token, message["id"])
    if not data.startswith(b"%PDF"):
        log.warning("[%s] %s 은(는) 실제 PDF 형식이 아니지만 그대로 저장합니다", chat_name, file_name)
    path = save_pdf(cfg, chat_name, file_name, data)
    log.info("[%s] 저장 완료 → %s", chat_name, path)


def handle_events(cfg, payload):
    for event in payload.get("events", []):
        try:
            handle_event(cfg, event)
        except Exception:
            log.exception("이벤트 처리 중 오류: %s", json.dumps(event, ensure_ascii=False))


# ---------------------------------------------------------------- 웹훅 서버

def verify_signature(secret, body, signature):
    expected = base64.b64encode(hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(expected, signature)


class WebhookHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != WEBHOOK_PATH:
            self.send_response(404)
            self.end_headers()
            return
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        try:
            cfg = load_config()
        except FatalError as e:
            # 실행 중에 config.json을 고치다가 잘못 저장한 경우. 고치면 다음 요청부터 정상 처리된다
            log.error("%s", e)
            self.send_response(500)
            self.end_headers()
            return
        if not verify_signature(cfg["channel_secret"], body, self.headers.get("X-Line-Signature", "")):
            log.warning("서명이 맞지 않는 요청을 무시했습니다 (channel_secret 확인 필요)")
            self.send_response(400)
            self.end_headers()
            return
        # LINE은 빠른 응답을 기대하므로 먼저 200을 보내고 다운로드는 별도 스레드에서 한다
        self.send_response(200)
        self.end_headers()
        threading.Thread(target=handle_events, args=(cfg, json.loads(body)), daemon=True).start()

    def log_message(self, format, *args):
        pass  # 기본 접근 로그는 끈다


# ---------------------------------------------------------------- cloudflared 터널

def find_cloudflared():
    bundled = BASE_DIR / "cloudflared.exe"  # 설치 패키지에 같이 들어 있는 경우
    if bundled.exists():
        return str(bundled)
    found = shutil.which("cloudflared")
    if found:
        return found
    for candidate in (
        Path(r"C:\Program Files (x86)\cloudflared\cloudflared.exe"),
        Path(r"C:\Program Files\cloudflared\cloudflared.exe"),
    ):
        if candidate.exists():
            return str(candidate)
    return None


def start_tunnel(port, timeout=60):
    """cloudflared 임시 터널을 띄우고 (프로세스, 주소)를 돌려준다. 주소를 못 얻으면 None."""
    exe = find_cloudflared()
    if not exe:
        raise FatalError(
            "cloudflared를 찾을 수 없습니다. 아래 명령으로 설치한 뒤 새 터미널에서 다시 실행하세요.\n"
            "    winget install --id Cloudflare.cloudflared"
        )
    proc = subprocess.Popen(
        [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    kill_with_this_program(proc)
    lines = queue.Queue()
    url_found = threading.Event()

    def drain():
        # 파이프가 가득 차서 cloudflared가 멈추지 않도록 출력을 계속 읽어준다 (주소를 찾은 뒤에는 버림)
        for line in proc.stdout:
            if not url_found.is_set():
                lines.put(line)

    threading.Thread(target=drain, daemon=True).start()

    pattern = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
    recent = collections.deque(maxlen=5)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            line = lines.get(timeout=1)
        except queue.Empty:
            if proc.poll() is not None:
                break
            continue
        recent.append(line.strip())
        match = pattern.search(line)
        if match:
            url_found.set()
            return proc, match.group(0)
    proc.kill()
    log.warning("cloudflared 출력:\n    %s", "\n    ".join(recent) or "(없음)")
    return None


_job = None


def kill_with_this_program(proc):
    """이 프로그램이 어떻게 끝나든(오류, stop.bat, 작업 관리자) cloudflared도 같이 종료되게 한다.

    윈도우 Job Object에 KILL_ON_JOB_CLOSE를 걸고 cloudflared를 넣어두면,
    이 프로세스가 죽어서 Job 핸들이 닫힐 때 윈도우가 cloudflared를 종료한다.
    """
    global _job
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    if _job is None:
        class BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimit),
                ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
        job = kernel32.CreateJobObjectW(None, None)
        info = ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not job or not kernel32.SetInformationJobObject(
            job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
        ):
            log.warning("cloudflared 자동 종료 설정 실패 (오류 %d)", ctypes.get_last_error())
            return
        _job = job  # 핸들을 닫지 않고 프로그램이 끝날 때까지 들고 있는다

    if not kernel32.AssignProcessToJobObject(_job, int(proc._handle)):
        log.warning("cloudflared 자동 종료 설정 실패 (오류 %d)", ctypes.get_last_error())


def open_tunnel(cfg):
    """터널을 열고 Webhook URL을 등록한다. 인터넷이 안 되면 될 때까지 기다린다."""
    delay = 5
    while True:
        result = start_tunnel(cfg["port"])
        if result:
            proc, public_url = result
            log.info("터널 연결: %s", public_url)
            if register_webhook(cfg["channel_access_token"], public_url + WEBHOOK_PATH):
                return proc
            proc.kill()
            log.warning("이 터널 주소는 LINE에 등록되지 않아 새 주소로 다시 시도합니다.")
            continue
        log.warning("터널 주소를 얻지 못했습니다. %d초 후 다시 시도합니다.", delay)
        time.sleep(delay)
        delay = min(delay * 2, 60)


# ---------------------------------------------------------------- 실행

def setup_logging():
    fmt = logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S")
    file = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    file.setFormatter(fmt)
    log.addHandler(file)
    # 자동 실행(pythonw)일 때는 콘솔이 없으므로 로그 파일에만 쓴다
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(fmt)
        log.addHandler(console)
    log.setLevel(logging.INFO)


def retry_network(what, fn):
    """인터넷 연결 문제면 연결될 때까지 재시도한다 (부팅 직후 대비). 서버가 거절한 오류는 그대로 올린다."""
    delay = 5
    while True:
        try:
            return fn()
        except urllib.error.HTTPError:
            raise
        except OSError as e:  # URLError, TimeoutError 포함
            log.warning("%s 실패, %d초 후 다시 시도합니다: %s", what, delay, e)
            time.sleep(delay)
            delay = min(delay * 2, 60)


class WebhookServer(ThreadingHTTPServer):
    # 윈도우에서는 이 옵션이 켜져 있으면 같은 포트에 두 번 실행돼도 오류가 나지 않는다
    allow_reuse_address = False


def register_webhook(token, endpoint, attempts=24):
    """Webhook URL을 LINE에 등록한다. 등록하지 못하면 False.

    새 터널 주소는 DNS에 등록되기까지 몇 초~수십 초 걸리고, 그 전에는 LINE이 400으로 거절하므로 재시도한다.
    """
    for attempt in range(1, attempts + 1):
        try:
            retry_network("Webhook URL 등록", lambda: set_webhook_endpoint(token, endpoint))
            break
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise FatalError(f"Webhook URL 등록 실패 ({e}). channel_access_token을 확인하세요.")
            last_error = e
            log.info("새 주소가 아직 준비되지 않았습니다. 5초 후 다시 등록합니다. (%d/%d)", attempt, attempts)
            time.sleep(5)
    else:
        log.warning("Webhook URL 등록 실패: %s", last_error)
        return False
    log.info("Webhook URL 등록: %s", endpoint)
    # 새 터널 주소가 외부에서 접속 가능해지기까지 몇 초 걸릴 수 있다
    for attempt in range(1, 6):
        time.sleep(3)
        try:
            ok, detail = test_webhook_endpoint(token, endpoint)
        except urllib.error.URLError as e:
            ok, detail = False, e
        if ok:
            log.info("Webhook 연결 확인 완료")
            break
        log.info("Webhook 연결 확인 중... (%d/5)", attempt)
    else:
        log.warning("Webhook 연결 확인에 실패했습니다. 그래도 계속 실행합니다. 상세: %s", detail)
    warn_if_webhook_disabled(token)
    return True


def warn_if_webhook_disabled(token):
    """연결 테스트는 'Use webhook'이 꺼져 있어도 성공하므로 스위치 상태를 따로 확인한다. 이 스위치는 API로 켤 수 없다."""
    try:
        active = json.loads(line_request("GET", f"{API}/channel/webhook/endpoint", token)).get("active")
    except OSError as e:
        log.warning("Webhook 사용 여부를 확인하지 못했습니다: %s", e)
        return
    if not active:
        log.warning(
            "[주의] LINE에서 'Use webhook'이 꺼져 있어 메시지가 전달되지 않습니다.\n"
            "    LINE Developers 콘솔 → 채널 → Messaging API 탭 → Webhook settings → Use webhook 을 켜주세요."
        )


def main():
    cfg = load_config()
    token = cfg["channel_access_token"]

    try:
        server = WebhookServer(("127.0.0.1", cfg["port"]), WebhookHandler)
    except OSError:
        raise FatalError(f"포트 {cfg['port']}을(를) 쓸 수 없습니다. 프로그램이 이미 실행 중인지 확인하세요 (stop.bat으로 종료).")

    try:
        bot = retry_network("LINE 서버 연결", lambda: get_bot_info(token))
    except urllib.error.HTTPError as e:
        raise FatalError(f"LINE 봇 정보를 가져오지 못했습니다 (HTTP {e.code}). channel_access_token을 확인하세요.")
    log.info("봇 연결 성공: %s (%s)", bot.get("displayName"), bot.get("basicId"))

    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("웹훅 서버 시작: http://127.0.0.1:%d%s", cfg["port"], WEBHOOK_PATH)

    tunnel = None
    if cfg["public_url"]:
        if not register_webhook(token, cfg["public_url"].rstrip("/") + WEBHOOK_PATH):
            raise FatalError("public_url을 LINE에 Webhook URL로 등록하지 못했습니다. 주소를 확인하세요.")
    else:
        tunnel = open_tunnel(cfg)

    log.info("저장 폴더: %s", Path(cfg["save_dir"]).resolve())
    if cfg["save_all_chats"]:
        log.info("봇이 들어가 있는 모든 방의 PDF를 기다리는 중입니다. 종료하려면 Ctrl+C")
    elif cfg["allowed_chats"]:
        log.info("등록된 방 %d개에서 PDF를 기다리는 중입니다. 종료하려면 Ctrl+C", len(cfg["allowed_chats"]))
    else:
        log.info("아직 등록된 방이 없습니다. 봇을 방에 초대하면 방 ID가 여기 표시됩니다. 종료하려면 Ctrl+C")

    try:
        while True:
            time.sleep(1)
            if tunnel and tunnel.poll() is not None:
                log.warning("cloudflared 터널이 끊어졌습니다. 다시 연결합니다.")
                tunnel = open_tunnel(cfg)
    except KeyboardInterrupt:
        log.info("종료합니다.")
    finally:
        server.shutdown()
        if tunnel and tunnel.poll() is None:
            tunnel.terminate()


if __name__ == "__main__":
    setup_logging()
    try:
        main()
    except FatalError as e:
        log.error("[오류] %s", e)
        sys.exit(1)
    except Exception:
        log.exception("[오류] 예상치 못한 오류로 종료합니다")
        sys.exit(1)
