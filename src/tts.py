# -*- coding: utf-8 -*-
"""
服务端语音合成（朗读兜底）：给不支持 Web Speech API 的浏览器（微信内置浏览器等）
提供音频，前端用 <audio> 播放。

当前供应商：微软 Edge 免 key 接口（edge-tts 包，韩语神经音色）。
- 换供应商只改 _synthesize_to_file() 和 PROVIDER_TAG；缓存键带供应商标签，
  换供应商不会误用旧音色的音频
- 磁盘缓存 instance/tts_cache/（instance/ 已 gitignore），跨重启存活、可随时删
- 没装 edge-tts 也能启动 Flask：is_available() 返回 False，接口层给 503

国内 IP 出现 403 时的处置顺序（升级本包 → 校时钟 → 限速）见 DEPLOY.md。
"""
import asyncio
import hashlib
import inspect
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

try:
    import edge_tts
except ImportError:  # 依赖缺失时不影响 Flask 启动
    edge_tts = None

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROVIDER_TAG = 'edge'
VOICE = 'ko-KR-SunHiNeural'
LANG_VOICES = {
    'ko': VOICE,
    'zh': 'zh-CN-XiaoxiaoNeural',
}
RATE = '+0%'            # 常速，避免对话朗读听起来拖沓
MAX_TEXT_LEN = 300      # 素材最长实测 174 字，留足余量
SYNTH_TIMEOUT = 10      # 秒；gunicorn 只有 2 个 sync worker，挂死必须变成有界失败
CACHE_DIR = os.path.join(BASE_DIR, 'instance', 'tts_cache')
CACHE_MAX_FILES = 1200  # 最坏约 240MB；预热脚本会把库内 814 条都塞进来
MIN_AUDIO_BYTES = 200   # 空文件/坏文件视为失败
PART_TTL = 3600         # 超时后被丢弃的 .part 临时文件，1 小时后清理

_EXECUTOR = ThreadPoolExecutor(max_workers=2)  # 合成基本在等网络，2 个线程足够


class TtsError(Exception):
    """合成失败（网络不通/被限流/返回坏数据等），接口层转 502。"""


def is_available():
    """每次调用时判断，不缓存成常量。"""
    return edge_tts is not None


def _cache_path(text, voice=VOICE):
    key = hashlib.sha1(f'{PROVIDER_TAG}|{voice}|{RATE}|{text}'.encode('utf-8')).hexdigest()
    return os.path.join(CACHE_DIR, key + '.mp3')


def _synthesize_to_file(text, path, voice=VOICE):
    """调用 edge-tts 生成 mp3 文件。save 在 6.x/7.x 都是协程，用 isawaitable 兼容未来形状。"""
    comm = edge_tts.Communicate(text, voice, rate=RATE,
                                connect_timeout=5, receive_timeout=10)
    result = comm.save(path)
    if inspect.isawaitable(result):
        asyncio.run(result)


def _prune_cache():
    """超过上限按 mtime 削最旧；顺带清理超时残留的 .part 文件。"""
    try:
        names = os.listdir(CACHE_DIR)
    except OSError:
        return
    now = time.time()
    for name in names:
        if name.endswith('.part'):
            path = os.path.join(CACHE_DIR, name)
            try:
                if now - os.path.getmtime(path) > PART_TTL:
                    os.remove(path)
            except OSError:
                pass
    entries = [os.path.join(CACHE_DIR, n) for n in names if n.endswith('.mp3')]
    if len(entries) <= CACHE_MAX_FILES:
        return
    entries.sort(key=lambda p: os.path.getmtime(p))
    for path in entries[:len(entries) - CACHE_MAX_FILES]:
        try:
            os.remove(path)
        except OSError:
            pass


def is_cached(text, voice=VOICE):
    """该文本是否已有可用缓存（不触发合成）。"""
    path = _cache_path(text, voice)
    return os.path.exists(path) and os.path.getsize(path) >= MIN_AUDIO_BYTES


def get_audio_path(text, voice=VOICE):
    """返回可发送的 mp3 文件路径（缓存命中零联网）；失败抛 TtsError。"""
    if not is_available():
        raise TtsError('TTS 依赖未安装')
    if voice not in LANG_VOICES.values():
        raise TtsError('不支持的语音')
    cached = _cache_path(text, voice)
    if is_cached(text, voice):
        return cached
    os.makedirs(CACHE_DIR, exist_ok=True)
    # 先写临时文件，成功后再 os.replace 原子改名，避免半截文件被当成缓存命中
    fd, tmp = tempfile.mkstemp(suffix='.part', dir=CACHE_DIR)
    os.close(fd)
    try:
        future = _EXECUTOR.submit(_synthesize_to_file, text, tmp, voice)
        future.result(timeout=SYNTH_TIMEOUT)
    except Exception as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        # 日志用 ASCII：Windows 本地调试时控制台是 GBK，中文/emoji 会把错误处理本身弄崩
        print(f'[TTS] synth failed [{os.path.basename(cached)[:12]}]: {type(e).__name__}: {e}')
        raise TtsError(str(e))
    if not os.path.exists(tmp) or os.path.getsize(tmp) < MIN_AUDIO_BYTES:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise TtsError('生成的音频为空或过小')
    os.replace(tmp, cached)
    _prune_cache()
    return cached
