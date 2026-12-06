"""Camera and projector entry point for the PointAtlas exploration demo."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class Narrator:
    def __init__(self):
        self.proc = None

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None

    def speak(self, text):
        self.stop()
        if not text:
            return
        if sys.platform == 'win32':
            program = ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                       'Add-Type -AssemblyName System.Speech; '
                       '$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; '
                       '$v=$s.GetInstalledVoices() | Where-Object {$_.VoiceInfo.Culture.Name -like "zh*"} | Select-Object -First 1; '
                       'if($v){$s.SelectVoice($v.VoiceInfo.Name)}; $s.Speak($env:POINTATLAS_UTTERANCE)']
        elif sys.platform == 'darwin':
            program = ['say', '-v', 'Tingting', text]
        else:
            return
        if shutil.which(program[0]):
            self.proc = subprocess.Popen(program, env={**os.environ, 'POINTATLAS_UTTERANCE': text},
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run(args):
    import pygame
    from app import calib, calib_auto, config as C, display
    from app.camera import Camera
    from app.explore_commands import VoiceCommands, COMMANDS
    from app.explore_device import ClearView, DeskSession, relative_point, working_image
    from app.hand import create_tracker, DwellTracker, GestureHold

    if args.list:
        display.print_monitors()
        return
    cal = calib.Calibration.load(args.calib)
    if not args.calibrate and (cal is None or not cal.ok()):
        raise RuntimeError('请清空桌面，先用 --calibrate 为当前设备标定。')
    camera = Camera(prefer=args.camera)
    session = None
    voice = Narrator()
    commands = None
    try:
        screen, size = display.open_on_monitor(args.display)
        pygame.display.set_caption('指间万象 · 刘看山的探索桌')
        ox, oy, width, height = display.fit_frame(size)
        def to_screen(x, y):
            return round(ox + x * width), round(oy + y * height)
        if args.calibrate:
            pattern = calib_auto.render_pattern()
            surf = pygame.surfarray.make_surface(pattern[:, :, ::-1].swapaxes(0, 1))
            screen.blit(pygame.transform.smoothscale(surf, (width, height)), (ox, oy))
            pygame.display.flip()
            start = time.monotonic()
            while time.monotonic() - start < 12:
                if any(event.type == pygame.QUIT or event.type == pygame.KEYDOWN and
                       event.key == pygame.K_ESCAPE for event in pygame.event.get()):
                    return
                ok, frame, now = camera.read()
                if ok and time.monotonic() - start > 2:
                    cal = calib_auto.auto_calibrate(frame, fallback=False)
                    if cal and cal.ok():
                        cal.save(args.calib)
                        print(f'已保存此次设备标定 {args.calib}（残差 {cal.residual_mm:.2f} mm）')
                        return
            raise RuntimeError('未识别到完整棋盘格，请核对投影屏与相机取景后重新标定。')

        session = DeskSession(args.api)
        commands = VoiceCommands(args.voice_controls)
        tracker, dwell, palm = create_tracker(), DwellTracker(), GestureHold(hold_ms=800)
        clear_view = ClearView()
        font = pygame.font.SysFont('microsoftyahei,pingfangsc,simhei,arialunicodems', max(17, round(height * .032)))
        mascot = pygame.image.load(str(ROOT / 'frontend/assets/kanshan-front.png')).convert_alpha()
        mascot = pygame.transform.smoothscale_by(mascot, height * .15 / mascot.get_height())
        message = '把物品放好，移开手，让我先看一眼。'
        options, selected = [], None
        clock = pygame.time.Clock()
        source_label = ''
        last_point_time = float('-inf')
        palm_stopped = False
        running = True
        while running:
            for event in pygame.event.get():
                if event.type == pygame.QUIT or event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                    running = False
                if event.type == pygame.KEYDOWN and event.key in (pygame.K_SPACE, pygame.K_r):
                    session.interrupt()
                    voice.stop()
                    options, source_label = [], ''
                    message = '好，想听哪处，再指给我看。'
                    if event.key == pygame.K_r:
                        clear_view.clear()
                        selected = None
                        message = '请移开手，等桌上的物品静下来。'
            if not running:
                break
            ok, frame, now = camera.read()
            if not ok:
                raise RuntimeError('相机停止供图，请检查连接并重新启动。')
            command = commands.poll()
            if command == 'STOP':
                session.interrupt()
                voice.stop()
                options, source_label = [], ''
                message = '好，我停下来。想听哪处，再指给我看。'
            elif command and selected and clear_view.jpeg and not options:
                voice.stop()
                source_label = ''
                session.point(selected, COMMANDS[command])
                message = '我再看看相关的回答。'
            hand = tracker.detect(frame)
            if clear_view.observe(None if hand else working_image(frame, cal), now):
                session.set_view(clear_view)
                voice.stop()
                options, selected, source_label = [], None, ''
                message = '看清了！指着你想了解的地方，稍停一下。'
            hand_mm = cal.finger_to_mm([hand.tip])[0] if hand and hand.pointing else None
            if hand_mm is not None:
                last_point_time = now
            if hand is None and now - last_point_time < .15:
                point = dwell.peek(now)
            else:
                point = dwell.update(hand_mm, now)
            open_palm = palm.update(hand.gesture if hand else None, now) == 'open'
            if open_palm and not palm_stopped:
                session.interrupt()
                voice.stop()
                options, source_label = [], ''
                message = '好，换一处，再指给我看。'
            palm_stopped = open_palm
            screen.fill((0, 0, 0))
            if hand_mm is not None:
                cx, cy = hand_mm * C.PX_PER_M / 1000.
                pos = to_screen(cx / C.OUT_W, cy / C.OUT_H)
                pygame.draw.circle(screen, '#74EBDA', pos, 8 + round(point.progress * 10), 3)
            if point.triggered:
                cx, cy = (v * C.PX_PER_M / 1000. for v in point.point)
                xy = relative_point((cx, cy))
                question = ''
                if options and .83 <= cy / C.OUT_H <= .98 and .21 <= cx / C.OUT_W < .97:
                    idx = int((cx / C.OUT_W - .21) / .76 * len(options))
                    question, xy = options[idx], selected
                if xy and clear_view.jpeg:
                    voice.stop()
                    selected, options, source_label = xy, [], ''
                    session.point(xy, question)
                    message = '我去找一段和这里有关的知乎回答。'
            answer = session.result()
            if answer:
                message = answer.get('text') or '还没看清，再指一下吧。'
                options = (answer.get('options') or [])[:3]
                voice.speak(message)
                for source in answer.get('sources', []):
                    source_label = '知乎 · ' + source.get('author', '') + '  ' + source.get('title', '')
                    print(source.get('title'), source.get('author'), source.get('url'))
            screen.blit(mascot, to_screen(.035, .82))
            if options:
                for i, option in enumerate(options):
                    x = .21 + i * .76 / len(options)
                    rect = pygame.Rect(*to_screen(x, .83), round(width * .74 / len(options)), round(height * .15))
                    pygame.draw.rect(screen, '#214448', rect, border_radius=10)
                    label = font.render(option, True, '#D8FFF6')
                    if label.get_width() > rect.width - 10:
                        label = pygame.transform.smoothscale_by(label, (rect.width - 10) / label.get_width())
                    screen.blit(label, label.get_rect(center=rect.center))
            else:
                rows, row = [], ''
                for char in message:
                    if font.size(row + char)[0] > width * .76:
                        rows.append(row)
                        row = ''
                    row += char
                rows.append(row)
                for i, row in enumerate(rows[:3] if source_label else rows[:4]):
                    screen.blit(font.render(row, True, '#D8FFF6'), to_screen(.19, .815 + i * .042))
                if source_label:
                    caption = font.render(source_label, True, '#80B6AE')
                    scale = min(.68, (width * .78) / caption.get_width())
                    screen.blit(pygame.transform.smoothscale_by(caption, scale), to_screen(.19, .955))
            pygame.display.flip()
            clock.tick(24)
    finally:
        voice.stop()
        if commands:
            commands.close()
        camera.release()
        pygame.quit()
        if session:
            session.close()


def main():
    parser = argparse.ArgumentParser(description='指间万象实体探索桌')
    parser.add_argument('--api', default='http://127.0.0.1:18765')
    parser.add_argument('--camera', type=int, default=1)
    parser.add_argument('--display', type=int, default=1)
    parser.add_argument('--calib', type=Path, default=ROOT / 'data' / 'cache' / 'explore-calib.json')
    parser.add_argument('--calibrate', action='store_true')
    parser.add_argument('--voice-controls', action='store_true', help='启用 Windows 离线中文语音口令')
    parser.add_argument('--list', action='store_true', help='列出投影显示器')
    try:
        run(parser.parse_args())
    except (ImportError, RuntimeError, OSError) as exc:
        raise SystemExit(str(exc))


if __name__ == '__main__':
    main()
