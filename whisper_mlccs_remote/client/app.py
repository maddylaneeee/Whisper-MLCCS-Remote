from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode, urlparse, urlunparse

import requests
import urllib3
import websocket
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from PyQt6.QtCore import QSize, QThread, Qt, pyqtSignal
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QFont, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from whisper_mlccs_remote.common.auth import KeyFormatError, key_hash, normalize_key
from whisper_mlccs_remote.common.certs import fetch_server_certificate
from whisper_mlccs_remote.common.options import TranscriptionOptions
from whisper_mlccs_remote.common.protocol import AUTH_HEADER, CHUNK_SIZE, DISPLAY_FORMATS

from whisper_mlccs_remote.client.settings import load_settings, save_settings


urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def resource_path(*parts: str) -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)).joinpath(*parts)
    return Path(__file__).resolve().parents[2].joinpath(*parts)


def format_key_for_display(value: str) -> str:
    compact = "".join(ch for ch in (value or "").upper() if "A" <= ch <= "Z")[:25]
    return "-".join(compact[index:index + 5] for index in range(0, len(compact), 5))


def bind_key_formatter(line_edit: QLineEdit) -> None:
    state = {"busy": False}

    def _format(text: str) -> None:
        if state["busy"]:
            return
        formatted = format_key_for_display(text)
        if formatted == text:
            return
        state["busy"] = True
        cursor = len(formatted)
        line_edit.setText(formatted)
        line_edit.setCursorPosition(cursor)
        state["busy"] = False

    line_edit.textEdited.connect(_format)


class ServerRow(QWidget):
    changed = pyqtSignal()
    testRequested = pyqtSignal(object)
    removeRequested = pyqtSignal(object)
    moveUpRequested = pyqtSignal(object)
    moveDownRequested = pyqtSignal(object)

    def __init__(self, server_url: str = "", key_value: str = "") -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.server_edit = QLineEdit(server_url or "https://127.0.0.1:8765")
        self.server_edit.setPlaceholderText("https://192.168.0.9:8765")
        self.key_edit = QLineEdit(format_key_for_display(key_value))
        self.key_edit.setPlaceholderText("XXXXX-XXXXX-XXXXX-XXXXX-XXXXX")
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Normal)
        bind_key_formatter(self.key_edit)
        self.status_label = QLabel("未测试")
        self.status_label.setMinimumWidth(78)
        test_btn = QPushButton("测试")
        up_btn = QPushButton("↑")
        down_btn = QPushButton("↓")
        remove_btn = QPushButton("删除")
        for button in (up_btn, down_btn):
            button.setFixedWidth(34)
        layout.addWidget(self.server_edit, 3)
        layout.addWidget(self.key_edit, 3)
        layout.addWidget(self.status_label, 1)
        layout.addWidget(test_btn)
        layout.addWidget(up_btn)
        layout.addWidget(down_btn)
        layout.addWidget(remove_btn)
        self.server_edit.textEdited.connect(self.changed)
        self.key_edit.textEdited.connect(self.changed)
        test_btn.clicked.connect(lambda: self.testRequested.emit(self))
        remove_btn.clicked.connect(lambda: self.removeRequested.emit(self))
        up_btn.clicked.connect(lambda: self.moveUpRequested.emit(self))
        down_btn.clicked.connect(lambda: self.moveDownRequested.emit(self))

    def payload(self) -> dict[str, str]:
        return {"server_url": self.server_edit.text().strip(), "key": self.key_edit.text().strip()}

    def set_payload(self, payload: dict[str, str]) -> None:
        self.server_edit.setText(payload.get("server_url", ""))
        self.key_edit.setText(format_key_for_display(payload.get("key", "")))


class DropZone(QLabel):
    fileDropped = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__("拖动音频/视频文件到这里\n客户端会先抽取并压缩音频后上传")
        self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumHeight(170)
        self.setStyleSheet(
            "QLabel { border: 2px dashed #5b7c99; border-radius: 8px; padding: 22px; "
            "background: #f7fafc; font-size: 15px; color: #17324d; }"
            "QLabel:hover { background: #eef6ff; border-color: #286aa6; }"
        )

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if urls:
            self.fileDropped.emit(urls[0].toLocalFile())


class UploadWorker(QThread):
    status = pyqtSignal(str)
    progress = pyqtSignal(int)
    transcript = pyqtSignal(str)
    outputReady = pyqtSignal(str, object)
    transferStats = pyqtSignal(str)
    finishedOk = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, server_url: str, key_value: str, media_path: str, options: dict, pinned_fingerprint: str | None) -> None:
        super().__init__()
        self.server_url = server_url.rstrip("/")
        self.key_value = key_value
        self.media_path = media_path
        self.options = options
        self.pinned_fingerprint = pinned_fingerprint
        self.job_id: str | None = None
        self.cancel_requested = False
        self.session = self._build_session()

    def cancel(self) -> None:
        self.cancel_requested = True
        if self.job_id:
            with contextlib.suppress(Exception):
                self.session.post(
                    f"{self.server_url}/api/jobs/{self.job_id}/cancel",
                    headers=self._headers(),
                    verify=False,
                    timeout=10,
                )

    def run(self) -> None:
        temp_dir: tempfile.TemporaryDirectory | None = None
        try:
            fingerprint = self._verify_pinned_certificate()
            self.status.emit(f"证书指纹已验证: {fingerprint}")
            media = Path(self.media_path)
            upload_path, temp_dir, compression_note = self._prepare_audio_upload(media)
            self.transferStats.emit(compression_note)
            digest = self._sha256_file(upload_path)
            payload = {
                "filename": upload_path.name,
                "total_size": upload_path.stat().st_size,
                "sha256": digest,
                "options": self.options,
            }
            self.status.emit("创建任务...")
            response = self.session.post(f"{self.server_url}/api/jobs", json=payload, headers=self._headers(), verify=False, timeout=30)
            response.raise_for_status()
            data = response.json()
            self.job_id = data["job"]["id"]
            chunk_size = int(data.get("chunk_size") or CHUNK_SIZE)
            self._upload(upload_path, chunk_size)
            self.status.emit("提交任务...")
            response = self.session.post(f"{self.server_url}/api/jobs/{self.job_id}/finalize", headers=self._headers(), verify=False, timeout=30)
            response.raise_for_status()
            outputs = self._stream_events()
            for name in outputs:
                self._download_output(name)
            with contextlib.suppress(Exception):
                self.session.post(f"{self.server_url}/api/jobs/{self.job_id}/cleanup", headers=self._headers(), verify=False, timeout=15)
            self.finishedOk.emit(self.job_id or "")
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            if temp_dir:
                temp_dir.cleanup()

    def _build_session(self) -> requests.Session:
        retry = Retry(
            total=4,
            connect=4,
            read=4,
            status=4,
            backoff_factor=0.6,
            status_forcelist=(408, 429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET", "POST", "PUT"}),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=4)
        session = requests.Session()
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        return session

    def _headers(self) -> dict[str, str]:
        return {AUTH_HEADER: key_hash(self.key_value)}

    def _verify_pinned_certificate(self) -> str:
        last_error: Exception | None = None
        for candidate in self._candidate_server_urls():
            try:
                _pem, fingerprint = fetch_server_certificate(candidate)
                self.server_url = candidate.rstrip("/")
                break
            except Exception as exc:
                last_error = exc
        else:
            raise RuntimeError(f"Could not reach server certificate endpoint: {last_error}")
        if self.pinned_fingerprint and fingerprint != self.pinned_fingerprint:
            raise RuntimeError(
                "Server certificate fingerprint changed. Refusing to connect until the saved pin is cleared."
            )
        return fingerprint

    def _candidate_server_urls(self) -> list[str]:
        raw = [part.strip().rstrip("/") for part in self.server_url.replace("\n", ",").replace(";", ",").split(",") if part.strip()]
        candidates: list[str] = []
        for item in raw:
            url = item if "://" in item else f"https://{item}"
            parsed = urlparse(url)
            if parsed.scheme != "https":
                parsed = parsed._replace(scheme="https")
                url = urlunparse(parsed)
            candidates.append(url)
        deduped: list[str] = []
        for item in candidates:
            if item not in deduped:
                deduped.append(item)
        return deduped

    def _ffmpeg_path(self) -> Path:
        candidates = []
        if getattr(sys, "frozen", False):
            candidates.append(Path(getattr(sys, "_MEIPASS", "")) / "bin" / "ffmpeg.exe")
            candidates.append(Path(sys.executable).resolve().parent / "ffmpeg.exe")
        project_root = Path(__file__).resolve().parents[2]
        candidates.append(project_root / "server" / "runtime" / "bin" / "ffmpeg.exe")
        found = shutil.which("ffmpeg")
        if found:
            candidates.append(Path(found))
        for path in candidates:
            if path and path.exists():
                return path
        raise RuntimeError("Client-side ffmpeg was not found. Rebuild the client or place ffmpeg.exe beside it.")

    def _prepare_audio_upload(self, media: Path) -> tuple[Path, tempfile.TemporaryDirectory, str]:
        temp_dir = tempfile.TemporaryDirectory(prefix="whisper_mlccs_audio_")
        temp_root = Path(temp_dir.name)
        source_size = media.stat().st_size
        ffmpeg = self._ffmpeg_path()
        attempts = [
            (
                temp_root / f"{media.stem}.opus.ogg",
                [str(ffmpeg), "-y", "-i", str(media), "-vn", "-map", "0:a:0?", "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "24k", "-application", "voip"],
            ),
            (
                temp_root / f"{media.stem}.mp3",
                [str(ffmpeg), "-y", "-i", str(media), "-vn", "-map", "0:a:0?", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "48k"],
            ),
            (
                temp_root / f"{media.stem}.wav",
                [str(ffmpeg), "-y", "-i", str(media), "-vn", "-map", "0:a:0?", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"],
            ),
        ]
        last_error = ""
        self.status.emit("正在本地抽取并压缩音频...")
        for target, command_prefix in attempts:
            command = [*command_prefix, str(target)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=None)
            if result.returncode == 0 and target.exists() and target.stat().st_size > 0:
                upload_size = target.stat().st_size
                saved = 0 if source_size <= 0 else max(0, int((1 - (upload_size / source_size)) * 100))
                return target, temp_dir, (
                    f"上传文件: {target.name} | 原始 {source_size / 1048576:.1f} MB -> "
                    f"音频 {upload_size / 1048576:.1f} MB | 节省约 {saved}% 带宽"
                )
            last_error = (result.stderr or result.stdout or "ffmpeg failed").strip()[-1200:]
        temp_dir.cleanup()
        raise RuntimeError(f"Could not extract audio. Upload aborted to avoid sending the full video.\n{last_error}")

    def _sha256_file(self, path: Path) -> str:
        hasher = hashlib.sha256()
        total = max(1, path.stat().st_size)
        sent = 0
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                hasher.update(chunk)
                sent += len(chunk)
                self.progress.emit(int(sent * 10 / total))
        return hasher.hexdigest()

    def _upload(self, path: Path, chunk_size: int) -> None:
        total = max(1, path.stat().st_size)
        offset = 0
        with path.open("rb") as handle:
            while not self.cancel_requested:
                chunk = handle.read(chunk_size)
                if not chunk:
                    break
                response = self.session.put(
                    f"{self.server_url}/api/jobs/{self.job_id}/upload",
                    params={"offset": offset},
                    data=chunk,
                    headers=self._headers(),
                    verify=False,
                    timeout=120,
                )
                if response.status_code == 409:
                    offset = self._remote_upload_offset()
                    handle.seek(offset)
                    continue
                response.raise_for_status()
                offset += len(chunk)
                self.progress.emit(10 + int(offset * 45 / total))
        if self.cancel_requested:
            raise RuntimeError("Cancelled.")

    def _stream_events(self) -> list[str]:
        query = urlencode({"key_hash": key_hash(self.key_value)})
        ws_url = self.server_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        url = f"{ws_url}/api/jobs/{self.job_id}/events?{query}"
        outputs: list[str] = []
        misses = 0
        while not self.cancel_requested:
            try:
                sock = websocket.create_connection(
                    url,
                    timeout=20,
                    header=[f"{AUTH_HEADER}: {key_hash(self.key_value)}"],
                    sslopt={"cert_reqs": ssl.CERT_NONE, "check_hostname": False},
                )
                misses = 0
                try:
                    while not self.cancel_requested:
                        raw = sock.recv()
                        event = json.loads(raw)
                        result = self._handle_event(event, outputs)
                        if result is not None:
                            return result
                finally:
                    sock.close()
            except Exception as exc:
                misses += 1
                self.status.emit(f"事件流断开，正在重连 ({misses})...")
                if misses >= 3:
                    self.status.emit("事件流不可用，切换到轮询回退...")
                    return self._poll_job_until_done(outputs)
                time.sleep(min(2 * misses, 8))
        raise RuntimeError("Cancelled.")

    def _handle_event(self, event: dict, outputs: list[str]) -> list[str] | None:
        event_type = event.get("type")
        if event_type in {"stdout", "stderr"}:
            text = event.get("text") or ""
            if text:
                self.transcript.emit(text)
        elif event_type == "queued":
            self.status.emit("任务已排队...")
        elif event_type == "started":
            self.status.emit("正在转写...")
            self.progress.emit(60)
        elif event_type == "output":
            name = event.get("name")
            if name and name not in outputs:
                outputs.append(name)
        elif event_type == "completed":
            result = event.get("outputs") or outputs
            self.progress.emit(90)
            return result
        elif event_type == "failed":
            raise RuntimeError(event.get("error") or "Server job failed.")
        elif event_type == "cancelled":
            raise RuntimeError("Cancelled.")
        return None

    def _remote_upload_offset(self) -> int:
        if not self.job_id:
            return 0
        response = self.session.get(f"{self.server_url}/api/jobs/{self.job_id}", headers=self._headers(), verify=False, timeout=20)
        response.raise_for_status()
        return int(response.json().get("job", {}).get("upload_offset") or 0)

    def _poll_job_until_done(self, outputs: list[str]) -> list[str]:
        while not self.cancel_requested:
            response = self.session.get(f"{self.server_url}/api/jobs/{self.job_id}", headers=self._headers(), verify=False, timeout=20)
            response.raise_for_status()
            job = response.json().get("job", {})
            status = job.get("status")
            if status == "queued":
                self.status.emit("任务已排队...")
            elif status == "running":
                self.status.emit("正在转写，使用轮询模式...")
                self.progress.emit(70)
            elif status == "completed":
                self.progress.emit(90)
                return job.get("outputs") or outputs
            elif status == "failed":
                raise RuntimeError(job.get("error") or "Server job failed.")
            elif status == "cancelled":
                raise RuntimeError("Cancelled.")
            time.sleep(3)
        raise RuntimeError("Cancelled.")

    def progress_value(self) -> int:
        return 60

    def _download_output(self, name: str) -> None:
        response = self.session.get(
            f"{self.server_url}/api/jobs/{self.job_id}/outputs/{name}",
            headers=self._headers(),
            verify=False,
            timeout=90,
        )
        response.raise_for_status()
        self.outputReady.emit(name, response.content)
        self.progress.emit(100)



class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.settings = load_settings()
        self.worker: UploadWorker | None = None
        self.media_path = ""
        self.pinned_fingerprint = self.settings.get("pinned_fingerprint")
        self.setWindowTitle("Whisper-MLCCS-Remote")
        icon_path = resource_path("resources", "logo", "MLCCS_audio_cloud_logo.ico")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1160, 820)
        self._build_ui()
        self._load_settings_into_ui()

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        root.setStyleSheet(
            """
            QWidget { font-family: "Microsoft YaHei", "Segoe UI", Arial; font-size: 10pt; }
            QWidget#root { background: #edf2f7; color: #12263a; }
            QWidget#tabInner, QScrollArea, QScrollArea > QWidget > QWidget { background: #ffffff; color: #12263a; }
            QLabel { color: #12263a; }
            QGroupBox { background: #ffffff; border: 1px solid #d7e0ea; border-radius: 8px; margin-top: 10px; padding: 12px; }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; color: #35546f; font-weight: 600; }
            QLineEdit, QComboBox, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox {
                background: #fbfdff; color: #12263a; border: 1px solid #c8d5e2; border-radius: 6px; padding: 6px;
            }
            QComboBox QAbstractItemView { background: #ffffff; color: #12263a; selection-background-color: #d7ebff; }
            QCheckBox { color: #12263a; spacing: 8px; background: transparent; }
            QCheckBox::indicator { width: 16px; height: 16px; }
            QCheckBox::indicator:unchecked { background: #ffffff; border: 1px solid #9fb2c5; border-radius: 4px; }
            QCheckBox::indicator:checked { background: #4db6c2; border: 1px solid #2b8791; border-radius: 4px; }
            QPushButton { background: #255f99; color: white; border: 0; border-radius: 6px; padding: 8px 14px; font-weight: 600; }
            QPushButton:hover { background: #1f527f; }
            QPushButton:disabled { background: #9badbd; }
            QTabWidget::pane { border: 1px solid #d7e0ea; border-radius: 8px; background: #ffffff; }
            QTabBar::tab { padding: 8px 12px; margin-right: 2px; border-top-left-radius: 6px; border-top-right-radius: 6px; }
            QTabBar::tab:selected { background: #ffffff; color: #12344f; font-weight: 600; }
            QTabBar::tab:!selected { background: #dfe8f1; color: #4d6478; }
            QProgressBar { border: 1px solid #b9c7d5; border-radius: 6px; text-align: center; background: #f7fafc; height: 22px; }
            QProgressBar::chunk { background: #2d8acb; border-radius: 5px; }
            """
        )

        header = QFrame()
        header.setObjectName("header")
        header.setStyleSheet(
            "QFrame#header { background: #12344f; border-radius: 8px; } "
            "QLabel { color: #eaf4ff; }"
        )
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 12, 16, 12)
        logo_path = resource_path("resources", "logo", "MLCCS_audio_cloud_logo_64.png")
        if logo_path.exists():
            logo = QLabel()
            logo.setPixmap(QPixmap(str(logo_path)).scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            header_layout.addWidget(logo)
        title_col = QVBoxLayout()
        title = QLabel("Whisper-MLCCS-Remote")
        title.setStyleSheet("font-size: 22px; font-weight: 700;")
        subtitle = QLabel("本地抽取压缩音频，远程 GPU 转写，断线自动恢复")
        subtitle.setStyleSheet("color: #bdd5ea;")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header_layout.addLayout(title_col, 1)
        self.status_label = QLabel("就绪")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.status_label.setStyleSheet("font-weight: 600;")
        header_layout.addWidget(self.status_label, 1)
        layout.addWidget(header)

        conn = QGroupBox("连接与认证")
        conn_layout = QGridLayout(conn)
        conn_layout.setHorizontalSpacing(10)
        self.server_url = QLineEdit("https://127.0.0.1:8765")
        self.server_url.setPlaceholderText("可填写多个地址，用逗号分隔；失败时会按顺序尝试")
        self.key_input = QLineEdit()
        self.key_input.setPlaceholderText("XXXXX-XXXXX-XXXXX-XXXXX-XXXXX")
        self.key_input.setEchoMode(QLineEdit.EchoMode.Normal)
        bind_key_formatter(self.key_input)
        self.ui_language = QComboBox()
        self.ui_language.addItems(["中文", "English"])
        self.test_btn = QPushButton("测试连接")
        self.test_btn.clicked.connect(self.test_connection)
        conn_layout.addWidget(QLabel("服务器:"), 0, 0)
        conn_layout.addWidget(self.server_url, 0, 1)
        conn_layout.addWidget(QLabel("密钥:"), 0, 2)
        conn_layout.addWidget(self.key_input, 0, 3)
        conn_layout.addWidget(self.ui_language, 0, 4)
        conn_layout.addWidget(self.test_btn, 0, 5)
        layout.addWidget(conn)

        work = QSplitter(Qt.Orientation.Horizontal)
        work.setChildrenCollapsible(False)

        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(10)

        upload_group = QGroupBox("上传")
        upload_layout = QVBoxLayout(upload_group)
        self.drop_zone = DropZone()
        self.drop_zone.fileDropped.connect(self.set_media_path)
        self.file_label = QLabel("未选择文件")
        self.file_label.setStyleSheet("color: #4d6478;")
        self.transfer_label = QLabel("等待任务")
        self.transfer_label.setWordWrap(True)
        self.transfer_label.setStyleSheet("color: #4d6478;")
        browse = QPushButton("选择文件")
        browse.clicked.connect(self.browse_file)
        upload_layout.addWidget(self.drop_zone)
        upload_layout.addWidget(self.file_label)
        upload_layout.addWidget(self.transfer_label)
        upload_layout.addWidget(browse)
        left_layout.addWidget(upload_group)

        controls_group = QGroupBox("运行")
        controls_layout = QVBoxLayout(controls_group)
        self.start_btn = QPushButton("开始转写")
        self.start_btn.setMinimumHeight(42)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setEnabled(False)
        self.start_btn.clicked.connect(self.start_job)
        self.cancel_btn.clicked.connect(self.cancel_job)
        self.progress = QProgressBar()
        controls_layout.addWidget(self.start_btn)
        controls_layout.addWidget(self.cancel_btn)
        controls_layout.addWidget(self.progress)
        left_layout.addWidget(controls_group)
        left_layout.addStretch()

        self.tabs = QTabWidget()
        self.link_rows: list[ServerRow] = []
        self._build_links_tab()
        self._build_basic_tab()
        self._build_output_tab()
        self._build_performance_tab()
        self._build_vad_tab()
        self._build_diarization_tab()
        self._build_audio_tab()
        self._build_advanced_tab()

        work.addWidget(left_panel)
        work.addWidget(self.tabs)
        work.setSizes([360, 680])
        layout.addWidget(work, 2)

        output_group = QGroupBox("实时转写输出")
        output_layout = QVBoxLayout(output_group)
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.output.setFont(QFont("Consolas", 10))
        self.output.setMinimumHeight(180)
        output_layout.addWidget(self.output)
        layout.addWidget(output_group, 1)
        self.setCentralWidget(root)

    def _scroll_tab(self) -> tuple[QWidget, QFormLayout]:
        tab = QWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        inner.setObjectName("tabInner")
        form = QFormLayout(inner)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        scroll.setWidget(inner)
        box = QVBoxLayout(tab)
        box.addWidget(scroll)
        return tab, form

    def _build_links_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        intro = QLabel("按优先级配置服务端。开始任务时会从上到下测试，选择第一个认证成功且空闲的服务端。")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        header = QHBoxLayout()
        for text, stretch in (("服务器 IP/端口", 3), ("密钥", 3), ("状态", 1), ("操作", 2)):
            label = QLabel(text)
            label.setStyleSheet("font-weight: 600; color: #35546f;")
            header.addWidget(label, stretch)
        layout.addLayout(header)
        self.links_container = QWidget()
        self.links_layout = QVBoxLayout(self.links_container)
        self.links_layout.setContentsMargins(0, 0, 0, 0)
        self.links_layout.setSpacing(8)
        layout.addWidget(self.links_container)
        buttons = QHBoxLayout()
        add_btn = QPushButton("新增服务端")
        save_btn = QPushButton("保存列表")
        test_all_btn = QPushButton("测试全部")
        add_btn.clicked.connect(lambda: self.add_server_row())
        save_btn.clicked.connect(self._save_ui_settings)
        test_all_btn.clicked.connect(self.test_all_servers)
        buttons.addWidget(add_btn)
        buttons.addWidget(save_btn)
        buttons.addWidget(test_all_btn)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch()
        self.tabs.addTab(tab, "链接")

    def add_server_row(self, server_url: str = "", key_value: str = "") -> ServerRow:
        row = ServerRow(server_url, key_value)
        row.changed.connect(self._save_ui_settings)
        row.testRequested.connect(self.test_server_row)
        row.removeRequested.connect(self.remove_server_row)
        row.moveUpRequested.connect(lambda r: self.move_server_row(r, -1))
        row.moveDownRequested.connect(lambda r: self.move_server_row(r, 1))
        self.link_rows.append(row)
        self.links_layout.addWidget(row)
        return row

    def remove_server_row(self, row: ServerRow) -> None:
        if len(self.link_rows) <= 1:
            row.server_edit.clear()
            row.key_edit.clear()
            row.status_label.setText("未测试")
        elif row in self.link_rows:
            self.link_rows.remove(row)
            row.setParent(None)
            row.deleteLater()
        self._save_ui_settings()

    def move_server_row(self, row: ServerRow, delta: int) -> None:
        if row not in self.link_rows:
            return
        old = self.link_rows.index(row)
        new = max(0, min(len(self.link_rows) - 1, old + delta))
        if old == new:
            return
        self.link_rows.pop(old)
        self.link_rows.insert(new, row)
        self.links_layout.removeWidget(row)
        self.links_layout.insertWidget(new, row)
        self._save_ui_settings()

    def server_entries(self) -> list[dict[str, str]]:
        entries = [row.payload() for row in getattr(self, "link_rows", [])]
        entries = [entry for entry in entries if entry.get("server_url") or entry.get("key")]
        if not entries:
            entries = [{"server_url": self.server_url.text().strip(), "key": self.key_input.text().strip()}]
        return entries

    def test_server_row(self, row: ServerRow) -> None:
        try:
            status = self.query_server_status(row.payload())
            row.status_label.setText("空闲" if not status.get("busy") else "忙碌")
            row.status_label.setStyleSheet("color: #1f7a4d;" if not status.get("busy") else "color: #9a5a00;")
        except Exception as exc:
            row.status_label.setText("失败")
            row.status_label.setStyleSheet("color: #b42318;")
            QMessageBox.warning(self, "测试失败", str(exc))

    def test_all_servers(self) -> None:
        for row in self.link_rows:
            try:
                status = self.query_server_status(row.payload())
                row.status_label.setText("空闲" if not status.get("busy") else "忙碌")
                row.status_label.setStyleSheet("color: #1f7a4d;" if not status.get("busy") else "color: #9a5a00;")
            except Exception:
                row.status_label.setText("失败")
                row.status_label.setStyleSheet("color: #b42318;")

    def query_server_status(self, entry: dict[str, str]) -> dict:
        server_url = (entry.get("server_url") or "").strip().rstrip("/")
        if not server_url:
            raise RuntimeError("服务端地址为空。")
        key_value = normalize_key(entry.get("key") or "")
        session = requests.Session()
        response = session.get(
            f"{server_url}/api/status",
            headers={AUTH_HEADER: key_hash(key_value)},
            verify=False,
            timeout=8,
        )
        response.raise_for_status()
        return response.json()

    def choose_idle_server(self) -> tuple[str, str]:
        failures: list[str] = []
        for row in self.link_rows:
            entry = row.payload()
            if not entry.get("server_url") or not entry.get("key"):
                continue
            try:
                status = self.query_server_status(entry)
                row.status_label.setText("空闲" if not status.get("busy") else "忙碌")
                row.status_label.setStyleSheet("color: #1f7a4d;" if not status.get("busy") else "color: #9a5a00;")
                if not status.get("busy"):
                    self.server_url.setText(entry["server_url"].strip().rstrip("/"))
                    self.key_input.setText(format_key_for_display(entry["key"]))
                    return self.server_url.text(), self.key_input.text()
            except Exception as exc:
                row.status_label.setText("失败")
                row.status_label.setStyleSheet("color: #b42318;")
                failures.append(f"{entry.get('server_url')}: {exc}")
        raise RuntimeError("没有找到空闲服务端。\n" + "\n".join(failures[-3:]))

    def _build_basic_tab(self) -> None:
        tab, form = self._scroll_tab()
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.addItems(["large-v3-turbo", "large-v3", "large-v2", "medium", "small", "base"])
        self.model.setMinimumWidth(220)
        self.task = QComboBox()
        self.task.addItems(["transcribe", "translate"])
        self.task.setMinimumWidth(160)
        self.language = QComboBox()
        self.language.setEditable(True)
        self.language.addItems(["auto", "zh", "en", "ja", "ko", "fr", "de", "es", "ru", "yue"])
        self.language.setMinimumWidth(140)
        self.initial_prompt = QPlainTextEdit()
        self.initial_prompt.setMaximumHeight(80)
        form.addRow("模型:", self.model)
        form.addRow("任务:", self.task)
        form.addRow("语言:", self.language)
        form.addRow("初始提示:", self.initial_prompt)
        self.tabs.addTab(tab, "基础")

    def _build_output_tab(self) -> None:
        tab = QWidget()
        layout = QGridLayout(tab)
        self.output_formats: dict[str, QCheckBox] = {}
        for index, fmt in enumerate(DISPLAY_FORMATS):
            cb = QCheckBox(fmt)
            self.output_formats[fmt] = cb
            layout.addWidget(cb, index // 4, index % 4)
        self.output_formats["srt"].setChecked(True)
        self.word_timestamps = QCheckBox("词级时间戳")
        self.highlight_words = QCheckBox("高亮词")
        layout.addWidget(self.word_timestamps, 3, 0)
        layout.addWidget(self.highlight_words, 3, 1)
        self.tabs.addTab(tab, "输出")

    def _build_performance_tab(self) -> None:
        tab, form = self._scroll_tab()
        self.device = QComboBox()
        self.device.addItems(["cuda", "cpu", "auto"])
        self.compute_type = QComboBox()
        self.compute_type.addItems(["float16", "float32", "int8", "int8_float16", "int8_bfloat16", "bfloat16"])
        self.temperature = QDoubleSpinBox()
        self.temperature.setRange(0.0, 2.0)
        self.temperature.setSingleStep(0.1)
        self.beam_size = QSpinBox()
        self.beam_size.setRange(1, 20)
        self.beam_size.setValue(5)
        self.best_of = QSpinBox()
        self.best_of.setRange(1, 20)
        self.best_of.setValue(5)
        self.patience = QDoubleSpinBox()
        self.patience.setRange(0.1, 10.0)
        self.patience.setValue(1.0)
        form.addRow("设备:", self.device)
        form.addRow("计算类型:", self.compute_type)
        form.addRow("Temperature:", self.temperature)
        form.addRow("Beam size:", self.beam_size)
        form.addRow("Best of:", self.best_of)
        form.addRow("Patience:", self.patience)
        self.tabs.addTab(tab, "性能")

    def _build_vad_tab(self) -> None:
        tab, form = self._scroll_tab()
        self.vad_enabled = QCheckBox("启用 VAD")
        self.vad_method = QComboBox()
        self.vad_method.setEditable(True)
        self.vad_method.addItems(["silero_v4_fw", "silero_v5", "pyannote"])
        self.vad_device = QComboBox()
        self.vad_device.addItems(["auto", "cuda", "cpu"])
        self.vad_threshold = QDoubleSpinBox()
        self.vad_threshold.setRange(0.0, 1.0)
        self.vad_threshold.setSingleStep(0.05)
        self.vad_threshold.setValue(0.5)
        self.vad_min_speech = QSpinBox()
        self.vad_min_speech.setRange(0, 10000)
        self.vad_min_speech.setValue(250)
        form.addRow(self.vad_enabled)
        form.addRow("方法:", self.vad_method)
        form.addRow("设备:", self.vad_device)
        form.addRow("阈值:", self.vad_threshold)
        form.addRow("最短语音 ms:", self.vad_min_speech)
        self.tabs.addTab(tab, "VAD")

    def _build_diarization_tab(self) -> None:
        tab, form = self._scroll_tab()
        self.diarize_enabled = QCheckBox("启用说话人分离")
        self.diarize_backend = QComboBox()
        self.diarize_backend.setEditable(True)
        self.diarize_backend.addItems(["pyannote_v3.1", "pyannote_v3.0"])
        self.diarize_device = QComboBox()
        self.diarize_device.addItems(["auto", "cuda", "cpu"])
        self.num_speakers = QSpinBox()
        self.num_speakers.setRange(0, 30)
        self.min_speakers = QSpinBox()
        self.min_speakers.setRange(0, 30)
        self.max_speakers = QSpinBox()
        self.max_speakers.setRange(0, 30)
        self.diarize_only = QCheckBox("仅分离说话人")
        self.return_embeddings = QCheckBox("返回 embeddings")
        form.addRow(self.diarize_enabled)
        form.addRow("后端:", self.diarize_backend)
        form.addRow("设备:", self.diarize_device)
        form.addRow("固定人数:", self.num_speakers)
        form.addRow("最少人数:", self.min_speakers)
        form.addRow("最多人数:", self.max_speakers)
        form.addRow(self.diarize_only)
        form.addRow(self.return_embeddings)
        self.tabs.addTab(tab, "说话人")

    def _build_audio_tab(self) -> None:
        tab, form = self._scroll_tab()
        self.audio_enabled = QCheckBox("启用音频预处理")
        self.convert_mp3 = QCheckBox("转换 MP3")
        self.keep_preprocessed = QCheckBox("保留预处理文件")
        self.gain_db = QDoubleSpinBox()
        self.gain_db.setRange(-30, 30)
        self.gain_db.setSuffix(" dB")
        self.normalize_loudness = QCheckBox("响度标准化")
        self.target_lufs = QDoubleSpinBox()
        self.target_lufs.setRange(-30, -10)
        self.target_lufs.setValue(-16)
        self.limit_true_peak = QCheckBox("限制 True Peak")
        self.limit_true_peak.setChecked(True)
        self.true_peak = QDoubleSpinBox()
        self.true_peak.setRange(-6, 0)
        self.true_peak.setValue(-1.5)
        self.target_lra = QDoubleSpinBox()
        self.target_lra.setRange(1, 20)
        self.target_lra.setValue(11)
        form.addRow(self.audio_enabled)
        form.addRow(self.convert_mp3)
        form.addRow(self.keep_preprocessed)
        form.addRow("增益:", self.gain_db)
        form.addRow(self.normalize_loudness)
        form.addRow("目标 LUFS:", self.target_lufs)
        form.addRow(self.limit_true_peak)
        form.addRow("True Peak:", self.true_peak)
        form.addRow("目标 LRA:", self.target_lra)
        self.tabs.addTab(tab, "音频")

    def _build_advanced_tab(self) -> None:
        tab, form = self._scroll_tab()
        self.extra_args = QPlainTextEdit()
        self.extra_args.setPlaceholderText("额外 faster-whisper-xxl 参数；input/output/model 参数会被服务端拒绝")
        form.addRow("Extra CLI:", self.extra_args)
        self.tabs.addTab(tab, "高级")

    def browse_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择音频/视频文件")
        if path:
            self.set_media_path(path)

    def set_media_path(self, path: str) -> None:
        self.media_path = path
        media = Path(path)
        self.drop_zone.setText(media.name)
        self.file_label.setText(f"{media.name} | {media.stat().st_size / 1048576:.1f} MB")
        self.transfer_label.setText("开始后将先在客户端抽取 16kHz 单声道音频并优先压缩为 Opus。")

    def collect_options(self) -> dict:
        formats = [fmt for fmt, cb in self.output_formats.items() if cb.isChecked()]
        return TranscriptionOptions.from_mapping({
            "model": self.model.currentText().strip(),
            "task": self.task.currentText(),
            "language": self.language.currentText().strip(),
            "compute_type": self.compute_type.currentText(),
            "device": self.device.currentText(),
            "temperature": self.temperature.value(),
            "beam_size": self.beam_size.value(),
            "best_of": self.best_of.value(),
            "patience": self.patience.value(),
            "initial_prompt": self.initial_prompt.toPlainText(),
            "output_formats": formats or ["srt"],
            "word_timestamps": self.word_timestamps.isChecked(),
            "highlight_words": self.highlight_words.isChecked(),
            "vad": {
                "enabled": self.vad_enabled.isChecked(),
                "method": self.vad_method.currentText(),
                "device": self.vad_device.currentText(),
                "threshold": self.vad_threshold.value(),
                "min_speech_duration_ms": self.vad_min_speech.value(),
            },
            "diarization": {
                "enabled": self.diarize_enabled.isChecked(),
                "backend": self.diarize_backend.currentText(),
                "device": self.diarize_device.currentText(),
                "num_speakers": self.num_speakers.value(),
                "min_speakers": self.min_speakers.value(),
                "max_speakers": self.max_speakers.value(),
                "diarize_only": self.diarize_only.isChecked(),
                "return_embeddings": self.return_embeddings.isChecked(),
            },
            "audio": {
                "enabled": self.audio_enabled.isChecked(),
                "convert_to_mp3": self.convert_mp3.isChecked(),
                "keep_preprocessed": self.keep_preprocessed.isChecked(),
                "gain_db": self.gain_db.value(),
                "normalize_loudness": self.normalize_loudness.isChecked(),
                "target_lufs": self.target_lufs.value(),
                "limit_true_peak": self.limit_true_peak.isChecked(),
                "true_peak_db": self.true_peak.value(),
                "target_lra": self.target_lra.value(),
            },
            "extra_cli_args": self.extra_args.toPlainText(),
        }).to_mapping()

    def validate_inputs(self) -> bool:
        if not self.media_path or not Path(self.media_path).exists():
            QMessageBox.warning(self, "文件", "请选择要转写的音频/视频文件。")
            return False
        return True

    def test_connection(self) -> None:
        try:
            entry = {"server_url": self.server_url.text().strip(), "key": self.key_input.text().strip()}
            status = self.query_server_status(entry)
            self.status_label.setText(f"连接成功: {'空闲' if not status.get('busy') else '忙碌'}")
            self._save_ui_settings()
        except Exception as exc:
            QMessageBox.warning(self, "连接失败", str(exc))

    def _check_cert_pin(self) -> str:
        worker = UploadWorker(
            self.server_url.text().rstrip("/"),
            self.key_input.text() or "AAAAA-AAAAA-AAAAA-AAAAA-AAAAA",
            "",
            {},
            self.pinned_fingerprint,
        )
        fingerprint = worker._verify_pinned_certificate()
        self.server_url.setText(worker.server_url)
        self.pinned_fingerprint = fingerprint
        return fingerprint

    def start_job(self) -> None:
        if not self.validate_inputs():
            return
        try:
            selected_server, selected_key = self.choose_idle_server()
        except Exception as exc:
            QMessageBox.warning(self, "没有可用服务端", str(exc))
            return
        fingerprint = self._check_cert_pin()
        self._save_ui_settings()
        self.output.clear()
        self.progress.setValue(0)
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.worker = UploadWorker(
            selected_server.rstrip("/"),
            selected_key,
            self.media_path,
            self.collect_options(),
            fingerprint,
        )
        self.worker.status.connect(self.status_label.setText)
        self.worker.progress.connect(self.progress.setValue)
        self.worker.transferStats.connect(self.transfer_label.setText)
        self.worker.transcript.connect(lambda text: self.output.append(text))
        self.worker.outputReady.connect(self.save_output_file)
        self.worker.finishedOk.connect(self.on_finished)
        self.worker.failed.connect(self.on_failed)
        self.worker.start()

    def cancel_job(self) -> None:
        if self.worker:
            self.worker.cancel()
            self.status_label.setText("正在取消...")

    def save_output_file(self, name: str, data: bytes) -> None:
        media = Path(self.media_path)
        target = media.with_suffix(Path(name).suffix)
        try:
            target.write_bytes(data)
            self.output.append(f"\nSaved: {target}")
            return
        except Exception:
            path, _ = QFileDialog.getSaveFileName(self, "保存字幕文件", str(target))
            if path:
                Path(path).write_bytes(data)
                self.output.append(f"\nSaved: {path}")

    def on_finished(self, job_id: str) -> None:
        self.status_label.setText(f"完成: {job_id}")
        self.start_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.worker = None

    def on_failed(self, error: str) -> None:
        self.status_label.setText(f"失败: {error}")
        self.start_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.worker = None

    def _save_ui_settings(self) -> None:
        payload = {
            "server_url": self.server_url.text(),
            "key": self.key_input.text(),
            "pinned_fingerprint": self.pinned_fingerprint,
            "ui_language": self.ui_language.currentText(),
            "servers": self.server_entries(),
        }
        save_settings(payload)

    def _load_settings_into_ui(self) -> None:
        self.server_url.setText(self.settings.get("server_url", self.server_url.text()))
        self.key_input.setText(format_key_for_display(self.settings.get("key", "")))
        index = self.ui_language.findText(self.settings.get("ui_language", "中文"))
        if index >= 0:
            self.ui_language.setCurrentIndex(index)
        servers = self.settings.get("servers") or []
        if not servers:
            servers = [{"server_url": self.server_url.text(), "key": self.key_input.text()}]
        for entry in servers:
            self.add_server_row(entry.get("server_url", ""), entry.get("key", ""))
        if not self.link_rows:
            self.add_server_row(self.server_url.text(), self.key_input.text())

    def closeEvent(self, event) -> None:
        self._save_ui_settings()
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei", 10))
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
