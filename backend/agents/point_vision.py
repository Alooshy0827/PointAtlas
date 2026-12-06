"""Visual identification at a selected point. The default provider runs locally."""
from contextlib import contextmanager
from io import BytesIO
import asyncio
import base64
import json
import logging
import math
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time

import httpx
from PIL import Image, ImageDraw

from backend.explore_timing import local_inference

LOG = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
ENGINE_DIR = ROOT / 'models' / 'point-vision' / 'llama-b12602'
QWEN3_FILE_SIZES = {'language.gguf': 2_497_281_664, 'vision.gguf': 453_974_304}


def _installed_model_dir(models):
    """Only select the new pair after both pinned artifacts are fully installed."""
    preferred = models / 'qwen3-vl-4b'
    try:
        if all((preferred / name).stat().st_size == size for name, size in QWEN3_FILE_SIZES.items()):
            return preferred
    except OSError:
        pass
    return models / 'point-vision'


MODEL_DIR = _installed_model_dir(ROOT / 'models')
_server = None
_url = ''
_key = ''
_requested = False
PROMPT = (
    '第二张中绿色准星的中心落在哪个东西上？object 填它所属的物品或生物，part 填中心直接可见的具体东西或部位。'
    '只用简短中文名词，不要人名、品牌或号码。看不清就留空。'
)
_SCHEMA = {"type": "object", "properties": {
    "object": {"type": "string"}, "part": {"type": "string"}},
    "required": ["object", "part"], "additionalProperties": False}
SINGLE_NAME_PROMPT = (
    '孩子点了第二张绿色准星正中央，问“我指的这个叫什么？”给他一个简短、常用、能在图中指出的中文名称。'
    '如果点的是一个物品或生物本身，直接说它的名字。如果点的是明显独立、可以单独指出的部位或配件，'
    '就说部位或配件的名字。不要用表面、中心、身体这类笼统的位置词代替具体名字。'
    '确实看不清就填空字符串。只输出 JSON，格式如 {"label":""}。'
)
_NAME_SCHEMA = {"type": "object", "properties": {"label": {"type": "string"}},
                "required": ["label"], "additionalProperties": False}
SCENE_PROFILE_PROMPT = (
    '请先理解整张照片的整体场景。subject 填画面主角或核心主题（一个简短常见中文名词，'
    '如 咖啡杯、水果、自行车、宇航员、猫咪、火车票、厨房，看不清就留空）；'
    'context 填最多三个能概括画面场景或配套物品的简短中文名词（不要人名、品牌或号码）。'
    '只输出 JSON，格式如 {"subject":"","context":[]}。'
)
_SCENE_PROFILE_SCHEMA = {
    "type": "object",
    "properties": {
        "subject": {"type": "string"},
        "context": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
    },
    "required": ["subject", "context"],
    "additionalProperties": False,
}
_DEEPSEEK_KEYS = ("POINTATLAS_DEEPSEEK_API_KEY", "DEEPSEEK_API_KEY")
_DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"


class PointNameUnavailable(RuntimeError):
    """The selected provider could not return a usable response."""


def available():
    return _server is not None and _server.poll() is None


def _stop_local_server():
    if available():
        _server.terminate()
        try:
            _server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _server.kill()
            _server.wait()


@contextmanager
def local_model():
    """Own the process for the lifetime of this web server; no system installation."""
    global _server, _url, _key, _requested
    server_name = 'llama-server.exe' if os.name == 'nt' else 'llama-server'
    exe = MODEL_DIR / 'llama-b12602' / server_name
    if not exe.is_file():
        exe = ENGINE_DIR / server_name
    model = MODEL_DIR / 'language.gguf'
    projector = MODEL_DIR / 'vision.gguf'
    _requested = all(p.is_file() for p in (exe, model, projector))
    if not _requested:
        yield
        return
    log = ROOT / 'data' / 'cache' / 'point-vision.log'
    try:
        try:
            with socket.socket() as reserved:
                reserved.bind(('127.0.0.1', 0))
                port = reserved.getsockname()[1]
            _key = secrets.token_urlsafe(32)
            _url = f'http://127.0.0.1:{port}'
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open('wb') as stream:
                _server = subprocess.Popen(
                    [str(exe), '-m', str(model), '--mmproj', str(projector),
                     '--host', '127.0.0.1', '--port', str(port), '--parallel', '1',
                     '-c', '4096', '--no-webui', '--no-warmup', '--image-max-tokens', '640'],
                    stdout=stream, stderr=subprocess.STDOUT,
                    env={**{k: v for k, v in os.environ.items() if k not in _DEEPSEEK_KEYS},
                         'LLAMA_API_KEY': _key})
        except OSError as exc:
            LOG.warning('本地点选模型无法启动 (%s)', type(exc).__name__)
            yield
            return
        ready = False
        with httpx.Client(timeout=1, trust_env=False) as client:
            deadline = time.monotonic() + 50
            while available() and time.monotonic() < deadline:
                try:
                    if client.get(_url + '/health', headers=_headers()).status_code == 200:
                        ready = True
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(.25)
        if not ready:
            _stop_local_server()
            LOG.warning('本地点选视觉模型启动失败，详细信息见 %s', log)
        yield
    finally:
        _stop_local_server()
        _server = None
        _url = _key = ''
        _requested = False


def failed_to_start():
    return _requested and not available()


def _headers():
    return {'Authorization': 'Bearer ' + _key}


async def _post_local(client, payload):
    # Queue only inference: cropping, OCR and other users' Zhihu calls can overlap.
    # Include the wait in the existing model deadline so a burst cannot hang a click.
    try:
        async with asyncio.timeout(35), local_inference():
            return await client.post(_url + '/v1/chat/completions', headers=_headers(), json=payload)
    except TimeoutError as exc:
        raise httpx.ReadTimeout("本地识图等待超时") from exc


def _image_part(image):
    buf = BytesIO()
    image.save(buf, 'JPEG', quality=92)
    uri = 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
    return {'type': 'image_url', 'image_url': {'url': uri}}


def _views(path, x, y):
    with Image.open(path) as source:
        scene = source.convert('RGB')
    w, h = scene.size
    px, py = round(x * (w - 1)), round(y * (h - 1))
    span = min(min(w, h), max(2, round(min(w, h) * .40)))
    left = max(0, min(w - span, px - span // 2))
    top = max(0, min(h - span, py - span // 2))
    region = scene.crop((left, top, left + span, top + span)).resize((448, 448), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(region)
    ax = (px - left) * 447 / max(1, span - 1)
    ay = (py - top) * 447 / max(1, span - 1)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        draw.line((ax + 11 * dx, ay + 11 * dy, ax + 23 * dx, ay + 23 * dy), fill='#00ff81', width=2)
    scene.thumbnail((420, 420), Image.Resampling.LANCZOS)
    return scene, region


def _point_message(path, x, y, prompt):
    scene, region = _views(path, x, y)
    content = [{'type': 'text', 'text': '第一张是场景参考。'}, _image_part(scene),
               {'type': 'text', 'text': '第二张是用户所指位置的放大图。'}, _image_part(region),
               {'type': 'text', 'text': prompt}]
    return scene, content


def _deepseek_key():
    for name in _DEEPSEEK_KEYS:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def point_name_available(provider="local"):
    """Local process status or cloud configuration presence, without a network probe."""
    if provider == "local":
        return available()
    if provider == "deepseek":
        return bool(_deepseek_key())
    raise ValueError("未知的点选识图服务")


def point_name_provider():
    """Selecting the cloud backend requires both an explicit switch and its server key."""
    requested = os.getenv("POINTATLAS_VISION_PROVIDER", "local").strip().lower()
    return "deepseek" if requested == "deepseek" and point_name_available("deepseek") else "local"


async def point_name(path, x, y, *, provider="local"):
    """Return one label, or '' for a valid abstention. Availability failures are distinct."""
    if not all(isinstance(v, (float, int)) and not isinstance(v, bool) and 0 <= v <= 1 for v in (x, y)):
        raise ValueError("点击坐标须为 0 到 1 之间的数")
    remote = provider == "deepseek"
    if remote:
        credential = _deepseek_key()
        if not credential:
            raise PointNameUnavailable("云端点选识图服务未配置")
        url, model = _DEEPSEEK_URL, "deepseek-flash"
        headers = {"Authorization": "Bearer " + credential}
        options = {"response_format": {"type": "json_object"}, "thinking": {"type": "disabled"}}
    else:
        if not point_name_available(provider):
            raise PointNameUnavailable("本地点选识图服务未就绪")
        model = "local"
        options = {"response_format": {"type": "json_schema", "json_schema": {"name": "point", "schema": _NAME_SCHEMA}}}
    timeout = 12 if remote else 35
    try:
        _, content = await asyncio.to_thread(_point_message, path, x, y, SINGLE_NAME_PROMPT)
        payload = {"model": model, "messages": [{"role": "user", "content": content}],
                   "temperature": 0, "max_tokens": 128, **options}
        async with asyncio.timeout(timeout), httpx.AsyncClient(
                timeout=httpx.Timeout(timeout, connect=3), trust_env=False, follow_redirects=False) as client:
            if remote:
                response = await client.post(url, headers=headers, json=payload)
            else:
                response = await _post_local(client, payload)
            response.raise_for_status()
            text = response.json()["choices"][0]["message"]["content"]
            label = json.loads(text)["label"]
            if not isinstance(label, str) or len(label.strip()) > 24:
                raise ValueError("invalid label")
            return label.strip()
    except (httpx.HTTPError, TimeoutError, ValueError, IndexError, KeyError, TypeError, OSError):
        # Do not propagate provider error bodies, request headers or embedded image data.
        raise PointNameUnavailable("点选识图服务未返回有效结果") from None


async def focused_label(path, x, y):
    """Read the pointed object when the first pass returned no usable part name."""
    if not available():
        return ""
    with Image.open(path) as source:
        scene = source.convert('RGB')
    w, h = scene.size
    px, py = round(x * (w - 1)), round(y * (h - 1))
    span = max(2, round(min(w, h) * .27))
    left, top = px - span // 2, py - span // 2
    # Keep the tapped pixel in the center, even for a click on an image edge.
    detail = scene.crop((left, top, left + span, top + span)).resize(
        (392, 392), Image.Resampling.LANCZOS)
    scene.thumbnail((420, 420), Image.Resampling.LANCZOS)
    sx, sy = round(x * scene.width), round(y * scene.height)
    radius = round(min(scene.size) * .105)
    ImageDraw.Draw(scene).rectangle((sx-radius, sy-radius, sx+radius, sy+radius),
                                   outline='#00ff81', width=2)
    message = [_image_part(scene), _image_part(detail), {'type': 'text', 'text':
        '第一张是整张照片，第二张是刚才点击位置的局部放大。第二张的中央是什么东西？'
        '只说一个最具体的名词，不说颜色，不说人名或图中印的文字。'}]
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(35, connect=2), trust_env=False) as client:
            response = await _post_local(client, {
                'model': 'local', 'messages': [{'role': 'user', 'content': message}],
                'max_tokens': 24, 'temperature': 0})
            response.raise_for_status()
            label = response.json()['choices'][0]['message']['content']
            return label.strip().strip('。') if isinstance(label, str) and len(label) <= 14 else ""
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        return ""


async def _read_scene(client, scene):
    message = [_image_part(scene), {'type': 'text', 'text':
        '整张照片的主角是什么？请用一个普通中文名词回答，例如物品种类、动物种类或穿制服人物的职业。'
        '不要姓名，不要品牌。只给名词。'}]
    try:
        reply = await _post_local(client, {
            'messages': [{'role': 'user', 'content': message}], 'max_tokens': 16, 'temperature': 0})
        reply.raise_for_status()
        name = reply.json()['choices'][0]['message']['content']
        return name.strip() if isinstance(name, str) and len(name.strip()) <= 24 else ""
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        return ""


async def scene_profile(path, *, provider=None):
    """Read the whole-frame subject and companion context nouns once per uploaded photo."""
    chosen = provider or point_name_provider()
    remote = chosen == "deepseek"
    if remote:
        credential = _deepseek_key()
        if not credential:
            return None
        url, model = _DEEPSEEK_URL, "deepseek-flash"
        headers = {"Authorization": "Bearer " + credential}
        options = {"response_format": {"type": "json_object"}, "thinking": {"type": "disabled"}}
    else:
        if not available():
            return None
        model = "local"
        options = {"response_format": {"type": "json_schema",
                                       "json_schema": {"name": "scene_profile", "schema": _SCENE_PROFILE_SCHEMA}}}
    timeout = 12 if remote else 30

    def build_message():
        with Image.open(path) as source:
            scene = source.convert('RGB')
        scene.thumbnail((420, 420), Image.Resampling.LANCZOS)
        return [_image_part(scene), {'type': 'text', 'text': SCENE_PROFILE_PROMPT}]

    try:
        content = await asyncio.to_thread(build_message)
        payload = {"model": model, "messages": [{"role": "user", "content": content}],
                   "temperature": 0, "max_tokens": 96, **options}
        async with asyncio.timeout(timeout), httpx.AsyncClient(
                timeout=httpx.Timeout(timeout, connect=3), trust_env=False, follow_redirects=False) as client:
            if remote:
                response = await client.post(url, headers=headers, json=payload)
            else:
                response = await _post_local(client, payload)
            response.raise_for_status()
            raw = json.loads(response.json()["choices"][0]["message"]["content"])
            if not isinstance(raw, dict):
                return None
            subject = raw.get("subject", "")
            context = raw.get("context", [])
            if not isinstance(subject, str) or not isinstance(context, list):
                return None
            clean_context = [item.strip() for item in context if isinstance(item, str) and 0 < len(item.strip()) <= 24][:4]
            return {"subject": subject.strip()[:24], "context": clean_context}
    except (httpx.HTTPError, TimeoutError, ValueError, IndexError, KeyError, TypeError, OSError):
        return None


async def scene_name(path, *, region=None):
    """Read an unmarked full frame or subject box without supplying a class label."""
    if not available():
        return ""
    with Image.open(path) as source:
        scene = source.convert('RGB')
    if region is not None:
        if (not isinstance(region, (list, tuple)) or len(region) != 4
                or not all(isinstance(v, (float, int)) and math.isfinite(v) for v in region)):
            return ""
        x, y, width, height = region
        if width <= 0 or height <= 0 or x >= 1 or y >= 1 or x + width <= 0 or y + height <= 0:
            return ""
        # A little space around the subject preserves ears/antlers at the
        # box edge; nearby animals should not dominate this species check.
        pad_x, pad_y = .04 * width, .04 * height
        w, h = scene.size
        box = (math.floor(w * max(0, x - pad_x)), math.floor(h * max(0, y - pad_y)),
               math.ceil(w * min(1, x + width + pad_x)), math.ceil(h * min(1, y + height + pad_y)))
        scene = scene.crop(box)
    scene.thumbnail((420, 420), Image.Resampling.LANCZOS)
    async with httpx.AsyncClient(timeout=httpx.Timeout(35, connect=2), trust_env=False) as client:
        return await _read_scene(client, scene)


async def identify(path, x, y, need_scene=False, *, scene_hint=""):
    if not available():
        return None
    scene, message = _point_message(path, x, y, PROMPT)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(35, connect=2), trust_env=False) as client:
            response = await _post_local(client, {
                'model': 'local', 'messages': [{'role': 'user', 'content': message}],
                'response_format': {'type': 'json_schema', 'json_schema': {'name': 'point', 'schema': _SCHEMA}},
                'max_tokens': 65, 'temperature': 0})
            response.raise_for_status()
            result = json.loads(response.json()['choices'][0]['message']['content'])
            if not isinstance(result, dict) or not all(isinstance(result.get(k), str) for k in ('object', 'part')):
                return None
            if need_scene and scene_hint:
                # This name was inferred from the same frame in isolation. Local
                # parts and owners must be recomputed on every new point.
                result['scene'] = scene_hint
            elif need_scene:
                subject = await _read_scene(client, scene)
                if subject:
                    result['scene'] = subject
            return result
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        LOG.warning('本地视觉请求未完成 (%s)', type(exc).__name__)
    return None
