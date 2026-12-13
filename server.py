#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phiedit-2573 Web 版本地服务端

功能：
  1. 托管前端静态文件（dist/ 或 dev 模式下的源文件）
  2. 提供 resources/ 静态资源（着色器、默认资源包、图标）
  3. 提供与 Electron IPC 一一对应的 REST API

所有数据存放在 ./userData 下（与 Electron 的 userData 结构保持一致）：
  userData/
    charts/
      list.json          # 谱面 ID 列表
      <chartId>/         # 单个谱面的文件夹
        info.txt         # 谱面信息
        <chartId>.json   # 谱面内容
        <chartId>.mp3    # 音乐
        <chartId>.png    # 背景
        ...
    temp/
    logs/
    settings.json
"""

import io
import json
import os
import re
import shutil
import string
import random
import zipfile
import logging
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote
from email.parser import BytesParser
from email.policy import default as email_default_policy

# ----------------------------------------------------------------------------
# 配置
# ----------------------------------------------------------------------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCES_DIR = os.path.join(BASE_DIR, "resources")
USER_DATA_DIR = os.path.join(BASE_DIR, "userData")
CHARTS_DIR = os.path.join(USER_DATA_DIR, "charts")
TEMP_DIR = os.path.join(USER_DATA_DIR, "temp")
LOGS_DIR = os.path.join(USER_DATA_DIR, "logs")
SETTINGS_FILE = os.path.join(USER_DATA_DIR, "settings.json")
CHART_LIST_FILE = os.path.join(CHARTS_DIR, "list.json")

# 前端构建产物目录（优先），否则回退到项目根（开发用）
DIST_DIR = os.path.join(BASE_DIR, "dist")

ENCODING = "utf-8"

AUDIO_EXTENSIONS = {"mp3", "wav", "ogg", "m4a", "flac", "aac", "opus"}
IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "bmp", "gif", "avif"}

INVALID_FILE_NAME_REGEX = re.compile(r'[\\/:*?"<>|]')

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("phiedit")


def ensure_dirs():
    for d in (USER_DATA_DIR, CHARTS_DIR, TEMP_DIR, LOGS_DIR):
        os.makedirs(d, exist_ok=True)
    if not os.path.exists(CHART_LIST_FILE):
        with open(CHART_LIST_FILE, "w", encoding=ENCODING) as f:
            f.write("[]")


# ----------------------------------------------------------------------------
# 工具函数
# ----------------------------------------------------------------------------

def ext_of(path: str) -> str:
    """返回带点的小写扩展名；无扩展名返回空串"""
    base = os.path.basename(path)
    if "." not in base:
        return ""
    return "." + base.rsplit(".", 1)[1].lower()


def is_image(path: str) -> bool:
    return ext_of(path).lstrip(".") in IMAGE_EXTENSIONS


def is_audio(path: str) -> bool:
    return ext_of(path).lstrip(".") in AUDIO_EXTENSIONS


def safe_join(root: str, *relative: str) -> str:
    """
    安全拼接路径，阻止越过 root 的路径穿越。
    抛 ValueError 表示路径非法。
    """
    parts = []
    for r in relative:
        # 统一为正斜杠后拆分，逐段校验
        for seg in str(r).replace("\\", "/").split("/"):
            if seg in ("", "."):
                continue
            if seg == "..":
                raise ValueError(f"非法路径：{relative}")
            parts.append(seg)
    full = os.path.join(root, *parts)
    real_root = os.path.realpath(root)
    real_full = os.path.realpath(full)
    if os.path.commonpath([real_root, real_full]) != real_root:
        raise ValueError(f"非法路径：{relative}")
    return full


def chart_dir(chart_id: str) -> str:
    return safe_join(CHARTS_DIR, chart_id)


def read_chart_list() -> list:
    try:
        with open(CHART_LIST_FILE, encoding=ENCODING) as f:
            data = json.load(f)
        if isinstance(data, list) and all(isinstance(x, str) for x in data):
            return data
    except Exception:
        pass
    return []


def write_chart_list(lst: list):
    with open(CHART_LIST_FILE, "w", encoding=ENCODING) as f:
        json.dump(lst, f)


def add_id_to_chart_list(chart_id: str):
    lst = read_chart_list()
    if chart_id in lst:
        lst.remove(chart_id)
    lst.insert(0, chart_id)
    write_chart_list(lst)


def delete_id_from_chart_list(chart_id: str):
    lst = read_chart_list()
    if chart_id in lst:
        lst.remove(chart_id)
        write_chart_list(lst)


def parse_info(text: str) -> dict:
    """对应 chartInfo.ts 的 parse()"""
    info = {
        "name": "unknown",
        "path": "unknown",
        "charter": "unknown",
        "composer": "unknown",
        "illustration": "unknown",
        "level": "SP Lv.?",
        "chart": "chart.json",
        "song": "music.mp3",
        "picture": "background.png",
    }
    for line in re.split(r"[\r\n]+", text or ""):
        kv = line.split(":")
        if len(kv) < 2:
            continue
        key = kv[0].strip().lower()
        value = ":".join(kv[1:]).strip()
        if key in ("name", "path", "charter", "composer", "level", "chart", "song", "picture"):
            info[key] = value
        elif key in ("illustration", "illustrator"):
            info["illustration"] = value
    return info


def format_info(info: dict) -> str:
    """对应 chartInfo.ts 的 format()"""
    return "\n".join([
        "#",
        f"Name: {info.get('name', 'unknown')}",
        f"Path: {info.get('path', 'unknown')}",
        f"Song: {info.get('song', '')}",
        f"Picture: {info.get('picture', '')}",
        f"Chart: {info.get('chart', '')}",
        f"Level: {info.get('level', 'SP Lv.?')}",
        f"Composer: {info.get('composer', 'unknown')}",
        f"Charter: {info.get('charter', 'unknown')}",
        f"Illustration: {info.get('illustration', 'unknown')}",
    ])


def read_chart_info(chart_id: str) -> dict:
    path = os.path.join(chart_dir(chart_id), "info.txt")
    with open(path, encoding=ENCODING) as f:
        return parse_info(f.read())


def write_chart_info(chart_id: str, new_info: dict):
    info = read_chart_info(chart_id)
    for k in ("name", "charter", "composer", "illustration", "level"):
        if k in new_info and new_info[k] is not None:
            info[k] = new_info[k]
    with open(os.path.join(chart_dir(chart_id), "info.txt"), "w", encoding=ENCODING) as f:
        f.write(format_info(info))


def create_random_chart_id(name: str) -> str:
    """生成不重复的谱面 ID"""
    base = re.sub(r'[\\/:*?"<>|\s]', "_", (name or "chart")).strip()[:24] or "chart"
    existing = set(read_chart_list())
    while True:
        suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
        candidate = f"{base}_{suffix}"
        if candidate not in existing and not os.path.exists(os.path.join(CHARTS_DIR, candidate)):
            return candidate


def zip_dir_to_bytes(folder: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _dirs, files in os.walk(folder):
            for name in files:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, folder).replace("\\", "/")
                zf.write(full, rel)
    return buf.getvalue()


# ----------------------------------------------------------------------------
# HTTP Handler
# ----------------------------------------------------------------------------

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".glsl": "text/plain; charset=utf-8",
    ".vsh": "text/plain; charset=utf-8",
    ".fsh": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".zip": "application/zip",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "PhieditWeb/0.1"

    # ---------- 基础响应工具 ----------

    def _send(self, status: int, body: bytes, content_type: str = "application/octet-stream", extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                # HTTP 头只允许 latin-1，避免因中文等字符导致编码异常
                try:
                    v.encode("latin-1")
                except UnicodeEncodeError:
                    from urllib.parse import quote
                    v = quote(v, safe="")
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                # 浏览器提前断开连接（如导入成功后立即跳转页面），属于正常现象，不记录为错误
                pass

    def _json(self, obj, status: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode(ENCODING)
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, message: str, status: int = 400):
        log.warning("错误 %s: %s", status, message)
        self._json({"error": message}, status)

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length > 0 else b""

    def _read_json(self):
        raw = self._read_body()
        if not raw:
            return {}
        return json.loads(raw.decode(ENCODING))

    # ---------- 静态文件 ----------

    def _serve_file(self, root: str, relative_path: str):
        try:
            full = safe_join(root, relative_path)
        except ValueError:
            return self._error("非法路径", 400)

        if os.path.isdir(full):
            full = os.path.join(full, "index.html")

        if not os.path.isfile(full):
            # SPA fallback：未知路径返回 index.html（前端路由）
            index = os.path.join(root, "index.html")
            if os.path.isfile(index) and not os.path.splitext(relative_path)[1]:
                full = index
            else:
                return self._error(f"文件不存在：{relative_path}", 404)

        ctype = CONTENT_TYPES.get(ext_of(full), "application/octet-stream")
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError as e:
            return self._error(f"读取失败：{e}", 500)
        self._send(200, data, ctype)

    def _serve_static(self, relative_path: str):
        """优先使用 dist/（含 index.html 的完整构建产物），否则回退到项目根"""
        dist_index = os.path.join(DIST_DIR, "index.html")
        root = DIST_DIR if os.path.isfile(dist_index) else BASE_DIR
        # 允许访问 resources/ 与 userData 之外的白名单目录
        if relative_path.startswith("resources/"):
            return self._serve_file(RESOURCES_DIR, relative_path[len("resources/"):])
        self._serve_file(root, relative_path)

    # ---------- 路由 ----------

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_HEAD(self):
        self._dispatch("GET")

    def _dispatch(self, method: str):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)

        try:
            if path.startswith("/api/"):
                return self._handle_api(method, path, query)
            # 静态文件
            if method != "GET":
                return self._error("方法不支持", 405)
            rel = path.lstrip("/")
            if rel == "":
                rel = "index.html"
            return self._serve_static(rel)
        except ValueError as e:
            return self._error(str(e), 400)
        except FileNotFoundError as e:
            return self._error(str(e), 404)
        except PermissionError as e:
            return self._error(str(e), 403)
        except (BrokenPipeError, ConnectionResetError):
            # 客户端提前断开：正常现象，不作为错误处理
            return
        except Exception as e:  # noqa: BLE001
            log.exception("未处理异常")
            try:
                return self._error(f"服务器内部错误：{e}", 500)
            except (BrokenPipeError, ConnectionResetError):
                return

    # ---------- API ----------

    def _handle_api(self, method: str, path: str, query: dict):
        route = path[len("/api/"):].rstrip("/")
        q = {k: v[0] for k, v in query.items()}

        # ----- 只读类 -----

        if route == "version" and method == "GET":
            return self._json({"version": "0.3.0-web"})

        if route == "tips" and method == "GET":
            tips_file = os.path.join(USER_DATA_DIR, "tips.txt")
            if os.path.isfile(tips_file):
                with open(tips_file, encoding=ENCODING) as f:
                    return self._json({"tips": f.read()})
            return self._json({"tips": ""})

        if route == "chart-list" and method == "GET":
            return self._json({"chartList": read_chart_list()})

        if route == "chart-info" and method == "GET":
            chart_id = q.get("chartId")
            if not chart_id:
                return self._error("缺少 chartId")
            return self._json({"info": read_chart_info(chart_id)})

        if route == "load-chart" and method == "GET":
            return self._load_chart(q)

        if route == "settings" and method == "GET":
            if os.path.isfile(SETTINGS_FILE):
                try:
                    with open(SETTINGS_FILE, encoding=ENCODING) as f:
                        return self._json({"settings": json.load(f)})
                except Exception:
                    pass
            return self._json({"settings": {}})

        if route == "shader" and method == "GET":
            return self._load_shader(q)

        if route == "resource-package" and method == "GET":
            p = os.path.join(RESOURCES_DIR, "DefaultResourcePackage.zip")
            with open(p, "rb") as f:
                return self._send(200, f.read(), "application/zip")

        if route == "chart-file" and method == "GET":
            return self._chart_file(q)

        if route == "export-folder-info" and method == "GET":
            folder = q.get("folderPath", "")
            if os.path.isdir(folder):
                return self._json({"exists": True, "files": os.listdir(folder)})
            return self._json({"exists": False, "files": []})

        if route == "cache-size" and method == "GET":
            return self._json({"size": self._folder_size(TEMP_DIR) + self._folder_size(LOGS_DIR)})

        # ----- 写入类 -----

        if route == "save-chart" and method == "POST":
            return self._save_chart()

        if route == "write-chart-info" and method == "POST":
            return self._write_chart_info_api()

        if route == "settings" and method == "POST":
            return self._save_settings()

        if route == "add-chart" and method == "POST":
            return self._add_chart()

        if route == "import-chart" and method == "POST":
            return self._import_chart(q)

        if route == "add-textures" and method == "POST":
            return self._add_textures(q)

        if route == "rename-chart-id" and method == "POST":
            return self._rename_chart_id()

        if route == "delete-chart" and method == "POST":
            return self._delete_chart(q, permanent=False)

        if route == "permanently-delete-chart" and method == "POST":
            return self._delete_chart(q, permanent=True)

        if route == "clear-cache" and method == "POST":
            self._empty_dir(TEMP_DIR)
            self._empty_dir(LOGS_DIR)
            return self._json({"ok": True})

        if route == "export-chart" and method == "POST":
            return self._export_chart()

        return self._error(f"未知接口：{route}", 404)

    # ---------- API 实现 ----------

    def _folder_size(self, folder: str) -> int:
        total = 0
        if not os.path.isdir(folder):
            return 0
        for root, _d, files in os.walk(folder):
            for n in files:
                try:
                    total += os.path.getsize(os.path.join(root, n))
                except OSError:
                    pass
        return total

    def _empty_dir(self, folder: str):
        if not os.path.isdir(folder):
            return
        for name in os.listdir(folder):
            full = os.path.join(folder, name)
            try:
                if os.path.isdir(full):
                    shutil.rmtree(full, ignore_errors=True)
                else:
                    os.remove(full)
            except OSError:
                pass

    def _load_chart(self, q: dict):
        chart_id = q.get("chartId")
        if not chart_id:
            return self._error("缺少 chartId")
        folder = chart_dir(chart_id)
        if not os.path.isdir(folder):
            return self._error(f"谱面不存在：{chart_id}", 404)

        info = read_chart_info(chart_id)

        def read_bytes(name):
            p = os.path.join(folder, name)
            if not os.path.isfile(p):
                return None
            with open(p, "rb") as f:
                return f.read()

        def read_text(name):
            p = os.path.join(folder, name)
            if not os.path.isfile(p):
                return None
            with open(p, encoding=ENCODING) as f:
                return f.read()

        music_name = info.get("song", "")
        bg_name = info.get("picture", "")
        chart_name = info.get("chart", "")

        music = read_bytes(music_name)
        background = read_bytes(bg_name)
        chart_content = read_text(chart_name) or ""
        extra_content = read_text("extra.json")

        # 收集判定线贴图（除背景外的所有图片）
        textures = {}
        for root, _dirs, files in os.walk(folder):
            for n in files:
                rel = os.path.relpath(os.path.join(root, n), folder).replace("\\", "/")
                if is_image(rel) and rel != bg_name.replace("\\", "/"):
                    with open(os.path.join(root, n), "rb") as f:
                        textures[rel] = self._b64(f.read())

        return self._json({
            "musicData": self._b64(music) if music else None,
            "backgroundData": self._b64(background) if background else None,
            "chartContent": chart_content,
            "textures": textures,
            "extraContent": extra_content,
            "info": info,
        })

    @staticmethod
    def _b64(data: bytes) -> str:
        import base64
        return base64.b64encode(data).decode("ascii")

    def _chart_file(self, q: dict):
        """按相对路径直接读取谱面文件夹内某文件（用于音乐/贴图按需加载）"""
        chart_id = q.get("chartId")
        name = q.get("name")
        if not chart_id or not name:
            return self._error("缺少 chartId 或 name")
        folder = chart_dir(chart_id)
        full = safe_join(folder, name)
        if not os.path.isfile(full):
            return self._error(f"文件不存在：{name}", 404)
        with open(full, "rb") as f:
            data = f.read()
        return self._send(200, data, CONTENT_TYPES.get(ext_of(full), "application/octet-stream"))

    def _load_shader(self, q: dict):
        name = q.get("name")
        if not name:
            return self._error("缺少 name")
        shaders_dir = os.path.join(RESOURCES_DIR, "shaders")
        vsh_path = os.path.join(shaders_dir, "default.vsh")
        fsh_path = os.path.join(shaders_dir, f"{name}.glsl")

        def read(p):
            if not os.path.isfile(p):
                return None
            with open(p, encoding=ENCODING) as f:
                return f.read()

        return self._json({"vsh": read(vsh_path), "fsh": read(fsh_path)})

    def _save_chart(self):
        body = self._read_json()
        chart_id = body.get("chartId")
        chart_content = body.get("chartContent", "")
        extra_content = body.get("extraContent")
        if not chart_id:
            return self._error("缺少 chartId")
        folder = chart_dir(chart_id)
        if not os.path.isdir(folder):
            return self._error(f"谱面不存在：{chart_id}", 404)
        info = read_chart_info(chart_id)
        chart_path = os.path.join(folder, info["chart"])
        with open(chart_path, "w", encoding=ENCODING) as f:
            f.write(chart_content)

        extra_path = os.path.join(folder, "extra.json")
        if extra_content is None:
            if os.path.isfile(extra_path):
                os.remove(extra_path)
        else:
            with open(extra_path, "w", encoding=ENCODING) as f:
                f.write(extra_content)
        return self._json({"ok": True})

    def _write_chart_info_api(self):
        body = self._read_json()
        chart_id = body.get("chartId")
        info = body.get("info") or body.get("infoObj") or {}
        if not chart_id:
            return self._error("缺少 chartId")
        write_chart_info(chart_id, info)
        return self._json({"ok": True})

    def _save_settings(self):
        body = self._read_json()
        settings = body.get("settings", body)
        with open(SETTINGS_FILE, "w", encoding=ENCODING) as f:
            json.dump(settings, f, ensure_ascii=False)
        return self._json({"ok": True})

    def _add_chart(self):
        """前端以 multipart 上传 music、background 与（可选）chartContent"""
        fields, files = self._parse_multipart()
        name = fields.get("name", "unknown")
        music_file = files.get("music")
        background_file = files.get("background")
        if not music_file or not background_file:
            return self._error("缺少音乐文件或背景图片")
        chart_id = create_random_chart_id(name)
        folder = chart_dir(chart_id)
        os.makedirs(folder, exist_ok=True)

        music_ext = ext_of(music_file["filename"]) or ".mp3"
        bg_ext = ext_of(background_file["filename"]) or ".png"
        music_name = chart_id + music_ext
        bg_name = chart_id + bg_ext
        chart_name = chart_id + ".json"

        with open(os.path.join(folder, music_name), "wb") as f:
            f.write(music_file["data"])
        with open(os.path.join(folder, bg_name), "wb") as f:
            f.write(background_file["data"])

        # 空谱面：优先使用前端 Chart 类生成的完整 JSON，缺失时才用内置骨架兜底
        chart_content = fields.get("chartContent")
        if not chart_content:
            chart_content = json.dumps(self._create_empty_chart(name), ensure_ascii=False)
        with open(os.path.join(folder, chart_name), "w", encoding=ENCODING) as f:
            f.write(chart_content)

        info_text = (
            f"#\nName: {name}\nCharter: unknown\nComposer: unknown\n"
            f"Illustrator: unknown\nSong: {music_name}\nPicture: {bg_name}\nChart: {chart_name}"
        )
        with open(os.path.join(folder, "info.txt"), "w", encoding=ENCODING) as f:
            f.write(info_text)

        add_id_to_chart_list(chart_id)
        return self._json({"chartId": chart_id})

    def _create_empty_chart(self, name: str) -> dict:
        """生成最小可用的空 RPE 谱面结构。
        （真正的结构由前端 Chart 类补齐，这里给出兼容骨架）"""
        def line(i):
            return {
                "id": i,
                "father": -1,
                "name": "",
                "texture": "line.png",
                "eventLayers": [{
                    "alphaEvents": [{"start": 255, "end": 255, "startTime": [0, 0, 1], "endTime": [0, 0, 1], "easingType": 1}],
                    "moveXEvents": [{"start": 0, "end": 0, "startTime": [0, 0, 1], "endTime": [0, 0, 1], "easingType": 1}],
                    "moveYEvents": [{"start": -250 if i == 0 else 250, "end": -250 if i == 0 else 250, "startTime": [0, 0, 1], "endTime": [0, 0, 1], "easingType": 1}],
                    "rotateEvents": [{"start": 0, "end": 0, "startTime": [0, 0, 1], "endTime": [0, 0, 1], "easingType": 1}],
                    "speedEvents": [{"start": 10, "end": 10, "startTime": [0, 0, 1], "endTime": [0, 0, 1], "easingType": 1}],
                    "notes": [],
                }],
            }
        return {
            "BPMList": [{"bpm": 120, "startTime": [0, 0, 1]}],
            "META": {"name": name},
            "judgeLineGroup": [],
            "judgeLineList": [line(i) for i in range(24)],
            "blockAreaList": [],
        }

    def _import_chart(self, q: dict):
        """导入谱面。请求体为原始 zip/pez 字节；format 为 rpe / official。"""
        raw = self._read_body()
        if not raw:
            return self._error("导入失败：内容为空")
        chart_format = (q.get("format") or "rpe").lower()
        # 说明：官方格式（official）已在浏览器端转谱为 RPE，这里收到的始终是 RPE 谱面，
        # 因此 rpe / official 两种取值在服务端的处理流程完全一致。
        log.info("导入谱面，format=%s，大小=%d 字节", chart_format, len(raw))
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            return self._error("导入失败：不是有效的压缩包")

        # 索引压缩包内文件（正斜杠）
        names = [n for n in zf.namelist() if not n.endswith("/")]
        normalized = {n.replace("\\", "/"): n for n in names}

        def find(name):
            return normalized.get(name.replace("\\", "/"))

        info_map = {}
        info_entry = find("info.txt")
        if info_entry:
            text = zf.read(info_entry).decode(ENCODING, errors="replace")
            info_map = parse_info(text)

        # 寻找谱面 json（含 META 或 judgeLineList）
        chart_entry = None
        music_entry = None
        bg_entry = None
        for n in names:
            if not re.search(r"\.(json|pec)$", n, re.I):
                continue
            try:
                obj = json.loads(zf.read(n).decode(ENCODING, errors="replace"))
            except Exception:
                continue
            if isinstance(obj, dict) and ("judgeLineList" in obj or "META" in obj):
                chart_entry = n
                prefix = n.rsplit("/", 1)[0] + "/" if "/" in n else ""
                meta = obj.get("META") or {}
                if isinstance(meta.get("song"), str) and find(prefix + meta["song"]):
                    music_entry = find(prefix + meta["song"])
                if isinstance(meta.get("background"), str) and find(prefix + meta["background"]):
                    bg_entry = find(prefix + meta["background"])
                break

        if chart_entry is None:
            return self._error("导入失败：压缩包内找不到谱面文件")

        if info_map.get("song") and find(info_map["song"]):
            music_entry = find(info_map["song"])
        if info_map.get("picture") and find(info_map["picture"]):
            bg_entry = find(info_map["picture"])

        if music_entry is None or bg_entry is None:
            for n in names:
                if music_entry is None and is_audio(n):
                    music_entry = n
                if bg_entry is None and is_image(n):
                    bg_entry = n

        if music_entry is None:
            return self._error("导入失败：找不到音乐文件")
        if bg_entry is None:
            return self._error("导入失败：找不到背景图片")

        name = info_map.get("name") or "unknown"
        try:
            obj = json.loads(zf.read(chart_entry).decode(ENCODING, errors="replace"))
            name = (obj.get("META") or {}).get("name") or name
        except Exception:
            pass

        chart_id = create_random_chart_id(name)
        folder = chart_dir(chart_id)
        os.makedirs(folder, exist_ok=True)

        music_ext = ext_of(music_entry) or ".mp3"
        bg_ext = ext_of(bg_entry) or ".png"
        chart_ext = ext_of(chart_entry) or ".json"
        music_name = chart_id + music_ext
        bg_name = chart_id + bg_ext
        chart_name = chart_id + chart_ext

        with open(os.path.join(folder, music_name), "wb") as f:
            f.write(zf.read(music_entry))
        with open(os.path.join(folder, bg_name), "wb") as f:
            f.write(zf.read(bg_entry))
        with open(os.path.join(folder, chart_name), "wb") as f:
            f.write(zf.read(chart_entry))

        # 其余图片作为贴图保留
        for n in names:
            if is_image(n) and n not in (music_entry, bg_entry):
                rel = n.replace("\\", "/")
                if rel.split("/")[0] == "..":
                    continue
                dst = safe_join(folder, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "wb") as f:
                    f.write(zf.read(n))

        info_text = "\n".join([
            "#",
            f"Name: {name}",
            f"Charter: {info_map.get('charter', 'unknown')}",
            f"Composer: {info_map.get('composer', 'unknown')}",
            f"Illustrator: {info_map.get('illustration', 'unknown')}",
            f"Level: {info_map.get('level', 'SP Lv.?')}",
            f"Song: {music_name}",
            f"Picture: {bg_name}",
            f"Chart: {chart_name}",
        ])
        with open(os.path.join(folder, "info.txt"), "w", encoding=ENCODING) as f:
            f.write(info_text)

        add_id_to_chart_list(chart_id)
        return self._json({"chartId": chart_id, "convertErrorMessages": []})

    def _add_textures(self, q: dict):
        """前端以 multipart 上传若干贴图图片"""
        chart_id = q.get("chartId")
        if not chart_id:
            return self._error("缺少 chartId")
        folder = chart_dir(chart_id)
        if not os.path.isdir(folder):
            return self._error(f"谱面不存在：{chart_id}", 404)
        _fields, files = self._parse_multipart()
        result = {}
        for key, item in files.items():
            filename = os.path.basename(item["filename"])
            if not is_image(filename):
                continue
            with open(os.path.join(folder, filename), "wb") as f:
                f.write(item["data"])
            result[filename] = self._b64(item["data"])
        return self._json({"textures": result})

    def _rename_chart_id(self):
        body = self._read_json()
        old = body.get("chartId") or body.get("oldChartId")
        new = body.get("newChartId")
        if not old or not new:
            return self._error("缺少 chartId 或 newChartId")
        if INVALID_FILE_NAME_REGEX.search(new):
            return self._error(f"无法修改谱面 ID 为 \"{new}\"，因为它不能被用作文件名")
        os.rename(chart_dir(old), chart_dir(new))
        lst = read_chart_list()
        if old in lst:
            lst[lst.index(old)] = new
            write_chart_list(lst)
        return self._json({"chartId": new})

    def _delete_chart(self, q: dict, permanent: bool):
        chart_id = q.get("chartId")
        if not chart_id:
            return self._error("缺少 chartId")
        folder = chart_dir(chart_id)
        if not os.path.isdir(folder):
            return self._error("删除谱面：路径不存在", 404)
        if permanent:
            shutil.rmtree(folder, ignore_errors=True)
            delete_id_from_chart_list(chart_id)
        else:
            # 软删除：移到 temp/recycle
            recycle = os.path.join(TEMP_DIR, "recycle")
            os.makedirs(recycle, exist_ok=True)
            dst = os.path.join(recycle, chart_id)
            if os.path.exists(dst):
                shutil.rmtree(dst, ignore_errors=True)
            shutil.move(folder, dst)
            delete_id_from_chart_list(chart_id)
        return self._json({"ok": True})

    def _export_chart(self):
        """导出为 zip，直接以二进制返回，前端用 Blob 下载"""
        body = self._read_json()
        chart_id = body.get("chartId")
        if not chart_id:
            return self._error("缺少 chartId")
        folder = chart_dir(chart_id)
        if not os.path.isdir(folder):
            return self._error(f"谱面不存在：{chart_id}", 404)
        data = zip_dir_to_bytes(folder)
        # 文件名可能含中文，HTTP 头只允许 latin-1，故使用 RFC 5987 的 filename* 形式
        from urllib.parse import quote
        ascii_name = "chart.zip"
        disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(chart_id + '.zip')}"
        self._send(200, data, "application/zip", {"Content-Disposition": disposition})

    # ---------- multipart 解析 ----------

    def _parse_multipart(self):
        ctype = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ctype:
            return {}, {}
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        msg = BytesParser(policy=email_default_policy).parsebytes(
            b"Content-Type: " + ctype.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + raw
        )
        fields, files = {}, {}
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            filename = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if name is None:
                continue
            if filename:
                files[name] = {"filename": filename, "data": payload}
            else:
                fields[name] = payload.decode(ENCODING, errors="replace")
        return fields, files


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Phiedit-2573 Web 本地服务")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    ensure_dirs()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    log.info("服务已启动：http://%s:%d  （静态目录：%s）",
             "localhost" if args.host == "0.0.0.0" else args.host,
             args.port,
             DIST_DIR if os.path.isdir(DIST_DIR) else BASE_DIR)
    log.info("用户数据目录：%s", USER_DATA_DIR)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("服务已停止")
        server.shutdown()


if __name__ == "__main__":
    main()
