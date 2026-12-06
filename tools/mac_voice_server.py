"""Run the dedicated Qwen3-TTS VoiceDesign worker on the Apple Silicon Mac."""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
from pathlib import Path
import wave

PORT = 17860
VOICE_DESCRIPTION = "标准普通话，温和清晰、有好奇心的年轻成年男声。语速适中，自然亲切，像在陪孩子一起观察和讲解。"


class VoiceHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.valid_peer() and self.path == "/health":
            self.reply(200, "text/plain; charset=utf-8", b"ready")
        else:
            self.send_error(404)

    def do_POST(self):
        if (not self.valid_peer() or self.path != "/speech"
                or self.headers.get("X-PointAtlas-Speech") != "1"
                or self.headers.get_content_type() != "application/json"):
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError("request length")
            text = json.loads(self.rfile.read(length))["text"].strip()
            if not 0 < len(text) <= 360:
                raise ValueError("text length")
        except (ValueError, KeyError, AttributeError, TypeError, UnicodeError):
            self.send_error(400)
            return
        try:
            pcm = self.server.synthesize(text)
        except Exception as error:
            self.log_error("Voice generation failed: %s", type(error).__name__)
            self.send_error(503)
            return
        self.reply(200, "audio/wav", pcm)

    def valid_peer(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def reply(self, status, content_type, data):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    from mlx_audio.tts.utils import load_model
    import numpy as np

    model = load_model(str(args.model.resolve()))

    def synthesize(text):
        output = BytesIO()
        with wave.open(output, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(model.sample_rate)
            for result in model.generate_voice_design(
                text=text, language="Chinese", instruct=VOICE_DESCRIPTION,
            ):
                samples = np.asarray(result.audio).reshape(-1)
                pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
                if output.tell() + pcm.nbytes > 3 * 1024 * 1024:
                    raise ValueError("audio exceeds response limit")
                wav.writeframesraw(pcm.tobytes())
        if len(output.getbuffer()) <= 44:
            raise ValueError("no audio samples")
        return output.getvalue()

    with HTTPServer(("127.0.0.1", PORT), VoiceHandler) as server:
        server.synthesize = synthesize
        print(f"VoiceDesign ready on 127.0.0.1:{PORT}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
