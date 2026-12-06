"""Whole-image observations owned by one uploaded frame, never by a process-wide index."""
from threading import Lock


class FrameVisionCache:
    def __init__(self):
        self._lock = Lock()
        self.whole = None
        self._ocr = None
        self.scene = ""  # The local VLM's description of the full frame.
        self.scene_terms = []  # Sanitized public nouns summarizing the full frame.
        self.scene_ready = False  # True once whole-frame understanding ran for this image.
        self.animals = {}  # Species confirmed for a specific detection box.

    def native(self, run):
        # A second point can arrive while a cancelled native reader is finishing.
        # Publish a complete snapshot once, without blocking other frames.
        with self._lock:
            if self.whole is None:
                data = run(False)
                if data.pop("whole_complete", False):
                    self.whole = {key: data[key] for key in ("lines", "regions", "scene", "native_available")}
                return data
            whole = self.whole
        crop = run(True)
        return {**whole, "local": crop["local"], "nearby": crop["nearby"]}

    def ocr(self, read):
        with self._lock:
            if self._ocr is None:
                self._ocr = read()
            return self._ocr
