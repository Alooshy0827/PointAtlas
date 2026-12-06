"""ASR 语音识别
使用 FunASR AutoModel (SenseVoice + FSMN-VAD + 标点恢复)
注：原计划 funasr-onnx 免torch，但 torch.onnx.export 与新版torch不兼容，
    且TTS已需要torch，故直接用funasr推理。
"""
from pathlib import Path

try:
    from funasr import AutoModel
    FUNASR_OK = True
except ImportError:
    FUNASR_OK = False

_model = None


def _lazy_load():
    global _model
    if not FUNASR_OK:
        raise RuntimeError("funasr 未安装，请执行: pip install funasr")
    if _model is None:
        print("[ASR] 加载 SenseVoice + FSMN-VAD + 标点模型 ...")
        _model = AutoModel(
            model="iic/SenseVoiceSmall",
            vad_model="iic/speech_fsmn_vad_zh-cn-16k-common-pytorch",
            punc_model="iic/punc_ct-transformer_cn-en-common-vocab471067-large",
            disable_update=True,
        )
    return _model


def unload() -> bool:
    """卸载 FunASR，把显存/内存让给 ComfyUI（backend/resource.py 调用）。"""
    global _model
    if _model is None:
        return False
    _model = None
    import gc
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass
    return True


def transcribe(audio_path: str | Path) -> list[dict]:
    """识别音频，返回分句结果列表 [{"text":..., "start":..., "end":...}]"""
    model = _lazy_load()
    result = model.generate(input=str(audio_path), batch_size_s=300)

    sentences = []
    if isinstance(result, list):
        for item in result:
            text = item.get("text", "")
            ts = item.get("timestamp", None)
            if ts and len(ts) >= 2:
                start, end = ts[0] / 1000.0, ts[-1] / 1000.0
            else:
                start, end = 0.0, 0.0
            if text.strip():
                sentences.append({"text": text.strip(), "start": start, "end": end})
    return sentences


def transcribe_text(audio_path: str | Path) -> str:
    """识别音频，返回合并后的纯文本。"""
    sents = transcribe(audio_path)
    return "".join(s["text"] for s in sents)


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        print(transcribe_text(sys.argv[1]))
