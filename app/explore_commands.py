"""Optional offline Windows voice commands. Only five actions leave the recognizer."""
import base64
import queue
import subprocess
import sys
import threading

COMMANDS = {
    'STOP': None, 'MORE': '再讲一点', 'WHY': '为什么', 'HISTORY': '以前呢', 'SOURCE': '这段从哪来',
}

# Requiring 看山 keeps an answer played by our own speaker from being treated
# as a follow-up. Emit ASCII action IDs regardless of the Windows console locale.
_RECOGNIZER = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$info=[System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() |
    Where-Object { $_.Culture.Name -like 'zh*' } | Select-Object -First 1
if (!$info) {exit 2}
$r=[System.Speech.Recognition.SpeechRecognitionEngine]::new($info)
$words=@{'看山停一下'='STOP';'看山再讲一点'='MORE';'看山为什么'='WHY';
         '看山以前呢'='HISTORY';'看山这段从哪来'='SOURCE'}
$choices=[System.Speech.Recognition.Choices]::new([string[]]@($words.Keys))
$builder=[System.Speech.Recognition.GrammarBuilder]::new()
$builder.Culture=$info.Culture
$builder.Append($choices)
$r.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder))
$r.SetInputToDefaultAudioDevice()
[Console]::WriteLine('READY')
while ($true) {
    $result=$r.Recognize([TimeSpan]::FromSeconds(3))
    if ($null -ne $result -and $result.Confidence -ge .7 -and $words.ContainsKey($result.Text)) {
        [Console]::WriteLine($words[$result.Text])
    }
}
"""


class VoiceCommands:
    def __init__(self, enabled):
        self.proc = None
        self.events = queue.SimpleQueue()
        if not enabled:
            return
        if sys.platform != 'win32':
            print('离线口令需要 Windows 中文语音识别。')
            return
        encoded = base64.b64encode(_RECOGNIZER.encode('utf-16le')).decode('ascii')
        try:
            self.proc = subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive',
                                          '-EncodedCommand', encoded],
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            print('未能启用离线语音口令，可以继续用手探索。')
            return
        threading.Thread(target=self._receive, daemon=True, name='device-voice').start()

    def _receive(self):
        with self.proc.stdout as stream:
            for line in stream:
                command = line.decode('ascii', errors='ignore').strip()
                if command == 'READY':
                    print('已启用中文口令，例如「看山停一下」。')
                if command in COMMANDS:
                    self.events.put(command)
        if self.proc.wait() != 0:
            print('语音口令已结束，请检查 Windows 中文语音识别及麦克风。')

    def poll(self):
        try:
            return self.events.get_nowait()
        except queue.Empty:
            return None

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
