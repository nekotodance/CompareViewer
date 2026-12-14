import sys
import os
from PyQt5.QtWidgets import QApplication, QMainWindow, QLabel, QWidget, QStatusBar, QHBoxLayout
from PyQt5.QtGui import QPixmap, QCursor, QIcon, QMovie, QImageReader
from PyQt5.QtCore import Qt, QPoint, QSize, QTimer
from PyQt5.QtMultimedia import QSound
import pvsubfunc
from natsort import os_sorted

try:
    import pygame
    HAS_PYGAME = True
except ImportError:
    HAS_PYGAME = False

# アプリ名称
WINDOW_TITLE = "Compare Viewer Multi 0.1.7"
# 設定ファイル
SETTINGS_FILE = "CompareViewerMulti_settings.json"
# 設定ファイルのキー名
SOUND_MOVE_TOP = "sound-move-top"
SOUND_MOVE_END = "sound-move-end"
GEOMETRY_X = "geometry-x"
GEOMETRY_Y = "geometry-y"
GEOMETRY_W = "geometry-w"
GEOMETRY_H = "geometry-h"
AUTO_INTERVAL = "auto-interval"
VISIBLE_COUNT = "visible-count"

SUPPORT_EXT = [".png", ".jpg", ".jpeg", ".webp"]
MAX_VIEW = 7

# 背景カラーをスロットごとに変更
BACK_COLORS = [
    "background-color: #202020;",
    "background-color: #1D1D1D;",
    "background-color: #1A1A1A;",
    "background-color: #171717;",
    "background-color: #141414;",
    "background-color: #111111;",
    "background-color: #0E0E0E;"
]

PAD_PROFILES = {
    "xinput": {
        "A": 0,
        "B": 1,
        "X": 2,
        "Y": 3,
        "L1": 4,
        "R1": 5,
        "SELECT": 6,
        "START": 7,
        "L3": 8,       # 左スティック押し込み
        "R3": 9,       # 右スティック押し込み
        "MENU": 10,
        "L2_BTN": None,
        "R2_BTN": None,
        "AXIS_LX": 0,
        "AXIS_LY": 1,
        "AXIS_RX": 2,
        "AXIS_RY": 3,
        "AXIS_LT": 4,
        "AXIS_RT": 5,
    },
    "bluetooth": {
        "A": 0,
        "B": 1,
        "X": 3,
        "Y": 4,
        "L1": 6,
        "R1": 7,
        "SELECT": 10,
        "START": 11,
        "MENU": 12,
        "L3": 13,
        "R3": 14,
        "L2_BTN": 8,
        "R2_BTN": 9,
        "AXIS_LX": 0,
        "AXIS_LY": 2,
        "AXIS_RX": 3,
        "AXIS_RY": 4,
        "AXIS_LT": None,
        "AXIS_RT": None,
    },
}

# 十字キーリピート設定（ミリ秒）
PAD_REPEAT_INITIAL_DELAY = 400  # 初回リピートまでの遅延（長め）
PAD_REPEAT_INTERVAL = 40        # 2回目以降のリピート間隔（早め）

# LT / RT アナログトリガー反応閾値
PAD_TRIGGER_THRESHOLD = 0.5


def detect_pad_profile(joystick):
    """接続状態（2.4GHz/XInput系 vs Bluetooth/D-Input系）を自動判定して (profile_name, profile_dict) を返す"""
    name = joystick.get_name().lower()
    guid = joystick.get_guid().lower()
    num_buttons = joystick.get_numbuttons()

    if "xbox" in name or "xinput" in name or "030000005e04" in guid:
        return "xinput", PAD_PROFILES["xinput"]

    if num_buttons <= 11:
        return "xinput", PAD_PROFILES["xinput"]

    return "bluetooth", PAD_PROFILES["bluetooth"]


class CompareViewer(QMainWindow):
    def __init__(self):
        super().__init__()
        self.visible_count = MAX_VIEW
        self.auto_interval = 4

        # 押下中のキーの順序を保持するリスト（押し順ケア用）
        self.active_swap_keys = []

        # ゲームパッド状態保持
        self.joystick = None
        self.pad_mode = "xinput"
        self.pad_profile = PAD_PROFILES["xinput"]
        self.prev_pad_buttons = set()
        self.prev_hat = (0, 0)
        self.lt_active = False
        self.rt_active = False
        # 左右移動リピート用状態: None, -1(左), 1(右)
        self.pad_repeat_dir = None
        self.pad_repeat_timer = QTimer(self)
        self.pad_repeat_timer.setSingleShot(True)
        self.pad_repeat_timer.timeout.connect(self.on_pad_repeat_timeout)

        self.pad_timer = QTimer(self)
        self.pad_timer.timeout.connect(self.poll_gamepad)

        # 自動ページ送り用タイマー
        self.auto_timer = QTimer(self)
        self.auto_timer.timeout.connect(lambda: self.navigate_images(1))

        self.init_ui()
        self.init_gamepad()

    def init_gamepad(self):
        if not HAS_PYGAME:
            return
        if not pygame.get_init():
            pygame.init()
        pygame.joystick.quit()
        pygame.joystick.init()
        self.joystick = None
        self.pad_mode = "xinput"
        self.pad_profile = PAD_PROFILES["xinput"]
        self.prev_pad_buttons = set()
        self.prev_hat = (0, 0)
        self.lt_active = False
        self.rt_active = False
        self.stop_pad_repeat()

        if pygame.joystick.get_count() > 0:
            self.joystick = pygame.joystick.Joystick(0)
            self.joystick.init()
            self.pad_mode, self.pad_profile = detect_pad_profile(self.joystick)
            if not self.pad_timer.isActive():
                self.pad_timer.start(16)  # 約60fpsでポーリング
        else:
            if self.pad_timer.isActive():
                self.pad_timer.stop()

    def reconnect_gamepad(self):
        if Qt.Key_Z in self.active_swap_keys:
            self.active_swap_keys.remove(Qt.Key_Z)
        self.init_gamepad()
        self.update_image()

    def toggle_minimize_restore(self):
        if self.isMinimized():
            self.showNormal()
            self.activateWindow()
        else:
            if self.fullscreen:
                self.toggleFullscreen()
            self.showMinimized()

    def start_pad_repeat(self, direction):
        self.pad_repeat_dir = direction
        self.navigate_images(direction)
        self.pad_repeat_timer.start(PAD_REPEAT_INITIAL_DELAY)

    def stop_pad_repeat(self, direction=None):
        if direction is not None and self.pad_repeat_dir is not None and self.pad_repeat_dir != direction:
            return
        self.pad_repeat_dir = None
        self.pad_repeat_timer.stop()

    def on_pad_repeat_timeout(self):
        if self.pad_repeat_dir is None:
            return
        self.navigate_images(self.pad_repeat_dir)
        self.pad_repeat_timer.start(PAD_REPEAT_INTERVAL)

    def poll_gamepad(self):
        if self.joystick is None:
            return
        pygame.event.pump()
        profile = self.pad_profile

        # --- 1. 上下左右キー（D-pad / Hat）---
        if self.joystick.get_numhats() > 0:
            hx, hy = self.joystick.get_hat(0)
        else:
            hx, hy = 0, 0
        prev_hx, prev_hy = self.prev_hat

        # 左右（カーソル左・右相当：押しっぱなしリピート対応）
        if hx != prev_hx:
            if hx < 0:
                self.start_pad_repeat(-1)
            elif hx > 0:
                self.start_pad_repeat(1)
            else:
                if prev_hx < 0:
                    self.stop_pad_repeat(-1)
                elif prev_hx > 0:
                    self.stop_pad_repeat(1)
                else:
                    self.stop_pad_repeat()

        # 上下（カーソル上・下相当）
        if hy != prev_hy:
            if hy < 0:
                # 下キー押下：Zキーと同じ（slot 1 と 2 の入替）
                if Qt.Key_Z not in self.active_swap_keys:
                    self.active_swap_keys.append(Qt.Key_Z)
                    self.update_image()
            elif prev_hy < 0 and hy >= 0:
                # 下キー離上
                if Qt.Key_Z in self.active_swap_keys:
                    self.active_swap_keys.remove(Qt.Key_Z)
                    self.update_image()
            elif hy > 0:
                # 上キー（カーソル上相当）
                pass

        self.prev_hat = (hx, hy)

        # --- 2. ABXYボタン（WASDキー相当）---
        num_buttons = self.joystick.get_numbuttons()
        current_buttons = {b for b in range(num_buttons) if self.joystick.get_button(b)}
        pressed = current_buttons - self.prev_pad_buttons
        released = self.prev_pad_buttons - current_buttons

        btn_a = profile["A"]
        btn_b = profile["B"]
        btn_x = profile["X"]
        btn_y = profile["Y"]
        btn_l1 = profile["L1"]
        btn_r1 = profile["R1"]
        btn_select = profile["SELECT"]
        btn_start = profile["START"]
        btn_l3 = profile["L3"]
        btn_r3 = profile["R3"]
        btn_menu = profile["MENU"]
        btn_l2 = profile["L2_BTN"]
        btn_r2 = profile["R2_BTN"]

        for btn in pressed:
            if btn_a is not None and btn == btn_a:
                # A -> Sキー（下：slot 1 と 2 の入替）
                if Qt.Key_Z not in self.active_swap_keys:
                    self.active_swap_keys.append(Qt.Key_Z)
                    self.update_image()
            elif btn_b is not None and btn == btn_b:
                # B -> Dキー（右/進む：キーリピート対応）
                self.start_pad_repeat(1)
            elif btn_x is not None and btn == btn_x:
                # X -> Aキー（左/戻る：キーリピート対応）
                self.start_pad_repeat(-1)
            elif btn_y is not None and btn == btn_y:
                # Y -> Wキー（上）
                pass
            elif btn_l1 is not None and btn == btn_l1:
                # L1
                pass
            elif btn_r1 is not None and btn == btn_r1:
                # R1
                pass
            elif btn_l2 is not None and btn == btn_l2:
                # L2（ボタン扱い機種：最小化/復元）
                self.toggle_minimize_restore()
                return
            elif btn_r2 is not None and btn == btn_r2:
                # R2（ボタン扱い機種：Enter相当の全画面切替）
                self.toggleFullscreen()
            elif btn_select is not None and btn == btn_select:
                # SELECT
                pass
            elif btn_start is not None and btn == btn_start:
                # START
                pass
            elif btn_l3 is not None and btn == btn_l3:
                # L3
                pass
            elif btn_r3 is not None and btn == btn_r3:
                # R3
                pass
            elif btn_menu is not None and btn == btn_menu:
                # MENU -> ESCキー相当（アプリ終了）
                self.appexit()
                return

        for btn in released:
            if btn_a is not None and btn == btn_a:
                if Qt.Key_Z in self.active_swap_keys:
                    self.active_swap_keys.remove(Qt.Key_Z)
                    self.update_image()
            elif btn_b is not None and btn == btn_b:
                self.stop_pad_repeat(1)
            elif btn_x is not None and btn == btn_x:
                self.stop_pad_repeat(-1)
            elif btn_y is not None and btn == btn_y:
                pass
            elif btn_l1 is not None and btn == btn_l1:
                pass
            elif btn_r1 is not None and btn == btn_r1:
                pass
            elif btn_l2 is not None and btn == btn_l2:
                pass
            elif btn_r2 is not None and btn == btn_r2:
                pass
            elif btn_select is not None and btn == btn_select:
                pass
            elif btn_start is not None and btn == btn_start:
                pass
            elif btn_l3 is not None and btn == btn_l3:
                pass
            elif btn_r3 is not None and btn == btn_r3:
                pass
            elif btn_menu is not None and btn == btn_menu:
                pass

        self.prev_pad_buttons = current_buttons

        # --- 3. LT / RT（アナログトリガー軸）---
        num_axes = self.joystick.get_numaxes()
        idx_lt = profile["AXIS_LT"]
        idx_rt = profile["AXIS_RT"]
        lt_val = self.joystick.get_axis(idx_lt) if idx_lt is not None and num_axes > idx_lt else 0.0
        rt_val = self.joystick.get_axis(idx_rt) if idx_rt is not None and num_axes > idx_rt else 0.0
        if lt_val > PAD_TRIGGER_THRESHOLD:
            if not self.lt_active:
                self.lt_active = True
                self.toggle_minimize_restore()
                return
        else:
            self.lt_active = False

        if rt_val > PAD_TRIGGER_THRESHOLD:
            if not self.rt_active:
                self.rt_active = True
                self.toggleFullscreen()
        else:
            self.rt_active = False

        # --- 4. 左アナログスティック ---
        idx_lx = profile["AXIS_LX"]
        idx_ly = profile["AXIS_LY"]
        lx = self.joystick.get_axis(idx_lx) if idx_lx is not None and num_axes > idx_lx else 0.0
        ly = self.joystick.get_axis(idx_ly) if idx_ly is not None and num_axes > idx_ly else 0.0
        if abs(lx) > 0.2 or abs(ly) > 0.2:
            # 左アナログスティック処理欄
            pass
        else:
            pass

        # --- 5. 右アナログスティック ---
        idx_rx = profile["AXIS_RX"]
        idx_ry = profile["AXIS_RY"]
        rx = self.joystick.get_axis(idx_rx) if idx_rx is not None and num_axes > idx_rx else 0.0
        ry = self.joystick.get_axis(idx_ry) if idx_ry is not None and num_axes > idx_ry else 0.0
        if abs(rx) > 0.2 or abs(ry) > 0.2:
            # 右アナログスティック処理欄
            pass
        else:
            pass

    def init_ui(self):
        self.image_paths = [None] * MAX_VIEW
        self.image_dirs = [None] * MAX_VIEW
        self.image_sizestr = [""] * MAX_VIEW
        self.imagefiles_digits = 1
        self.current_indices = [0] * MAX_VIEW
        self.soundMoveTop = ""
        self.soundMoveEnd = ""
        self.pydir = os.path.dirname(os.path.abspath(__file__))
        self.dragging = False
        self.last_pos = None
        self.fitscreen = -1
        self.fullscreen = False

        self.setWindowTitle(WINDOW_TITLE)
        self.setGeometry(0, 0, 1200, 600)
        self.setMinimumSize(400, 320)

        if not os.path.exists(SETTINGS_FILE):
            self.create_setting_file()
        self.load_settings()

        self.screenWidth = self.width()
        self.screenHeight = self.height()

        self.centralWidget = QWidget()
        self.setCentralWidget(self.centralWidget)
        self.layout = QHBoxLayout(self.centralWidget)
        self.layout.setSpacing(0)
        self.layout.setContentsMargins(0, 0, 0, 0)

        self.image_labels = [QLabel(self) for _ in range(MAX_VIEW)]
        for i, label in enumerate(self.image_labels):
            label.setStyleSheet(BACK_COLORS[i])
            label.setAlignment(Qt.AlignCenter)
            self.layout.addWidget(label)

        self.webpmovies = [None] * MAX_VIEW

        self.status_bar = QStatusBar()
        self.status_bar.setStyleSheet("""
            QStatusBar {
                background-color: #31363b;
            }
            QStatusBar::item {
                border: none;
            }
        """)
        self.setStatusBar(self.status_bar)

        self.status_labels = [QLabel(self) for _ in range(MAX_VIEW)]
        default_texts = [f"slot {i+1}" for i in range(MAX_VIEW)]

        layout_statusbar_widget = QWidget(self)
        self.layout_statusbar = QHBoxLayout(layout_statusbar_widget)
        self.layout_statusbar.setContentsMargins(0, 0, 0, 0)

        for i, label in enumerate(self.status_labels):
            label.setText(default_texts[i])
            label.setStyleSheet("color: white; font-family: 'MS Gothic'; font-size: 11px;")
            label.setAlignment(Qt.AlignCenter)
            self.layout_statusbar.addWidget(label)

        self.status_bar.addPermanentWidget(layout_statusbar_widget, 1)

        self.set_split_count(self.visible_count, save=False)

        if os.path.exists("res/CompareViewer.ico"):
            self.setWindowIcon(QIcon("res/CompareViewer.ico"))

        self.setAcceptDrops(True)

    def appexit(self):
        self.stop_pad_repeat()
        if self.pad_timer.isActive():
            self.pad_timer.stop()
        if self.auto_timer.isActive():
            self.auto_timer.stop()
        if self.fullscreen:
            self.toggleFullscreen()
        if HAS_PYGAME and pygame.get_init():
            pygame.quit()
        self.close()

    def create_setting_file(self):
        pvsubfunc.write_value_to_config(SETTINGS_FILE, SOUND_MOVE_TOP, "movetop.wav")
        pvsubfunc.write_value_to_config(SETTINGS_FILE, SOUND_MOVE_END, "moveend.wav")
        pvsubfunc.write_value_to_config(SETTINGS_FILE, AUTO_INTERVAL, 4)
        pvsubfunc.write_value_to_config(SETTINGS_FILE, VISIBLE_COUNT, MAX_VIEW)
        self.save_settings()

    def load_settings(self):
        self.soundMoveTop = pvsubfunc.read_value_from_config(SETTINGS_FILE, SOUND_MOVE_TOP)
        self.soundMoveEnd = pvsubfunc.read_value_from_config(SETTINGS_FILE, SOUND_MOVE_END)

        interval = pvsubfunc.read_value_from_config(SETTINGS_FILE, AUTO_INTERVAL)
        if interval is not None and isinstance(interval, int):
            self.auto_interval = max(1, interval)
        else:
            self.auto_interval = 4

        v_count = pvsubfunc.read_value_from_config(SETTINGS_FILE, VISIBLE_COUNT)
        if v_count is not None and isinstance(v_count, int):
            self.visible_count = max(1, min(MAX_VIEW, v_count))
        else:
            self.visible_count = MAX_VIEW

        geox = pvsubfunc.read_value_from_config(SETTINGS_FILE, GEOMETRY_X)
        geoy = pvsubfunc.read_value_from_config(SETTINGS_FILE, GEOMETRY_Y)
        geow = pvsubfunc.read_value_from_config(SETTINGS_FILE, GEOMETRY_W)
        geoh = pvsubfunc.read_value_from_config(SETTINGS_FILE, GEOMETRY_H)
        if any(val is None for val in [geox, geoy, geow, geoh]):
            self.setGeometry(0, 0, 1200, 600)
        else:
            self.setGeometry(geox, geoy, geow, geoh)

    def save_settings(self):
        pvsubfunc.write_value_to_config(SETTINGS_FILE, GEOMETRY_X, self.geometry().x())
        pvsubfunc.write_value_to_config(SETTINGS_FILE, GEOMETRY_Y, self.geometry().y())
        pvsubfunc.write_value_to_config(SETTINGS_FILE, GEOMETRY_W, self.geometry().width())
        pvsubfunc.write_value_to_config(SETTINGS_FILE, GEOMETRY_H, self.geometry().height())
        pvsubfunc.write_value_to_config(SETTINGS_FILE, AUTO_INTERVAL, self.auto_interval)
        pvsubfunc.write_value_to_config(SETTINGS_FILE, VISIBLE_COUNT, self.visible_count)

    def set_split_count(self, count, save=True):
        if count < 1 or count > MAX_VIEW:
            return
        self.visible_count = count

        for i in range(MAX_VIEW):
            is_visible = i < self.visible_count
            self.image_labels[i].setVisible(is_visible)
            self.status_labels[i].setVisible(is_visible)

        if save:
            self.save_settings()

        self.update_image()

    # 現在のキー押下順序を反映したスロット配置マッピングを取得
    def get_current_mapping(self):
        mapping = list(range(MAX_VIEW))
        # アクティブなスワップ操作を順次適用（押し順ケア）
        for key in self.active_swap_keys:
            if key == Qt.Key_Z:
                mapping[0], mapping[1] = mapping[1], mapping[0]
            elif key == Qt.Key_X:
                mapping[1], mapping[2] = mapping[2], mapping[1]
            elif key == Qt.Key_C:
                mapping[2], mapping[3] = mapping[3], mapping[2]
            elif key == Qt.Key_V:
                mapping[3], mapping[4] = mapping[4], mapping[3]
            elif key == Qt.Key_B:
                mapping[4], mapping[5] = mapping[5], mapping[4]
            elif key == Qt.Key_N:
                mapping[5], mapping[6] = mapping[6], mapping[5]
        return mapping

    def getParentDir(self, path):
        return os.path.basename(os.path.dirname(path))

    def toggle_auto_play(self):
        if self.auto_timer.isActive():
            self.auto_timer.stop()
        else:
            self.auto_timer.start(self.auto_interval * 1000)
        self.update_status_bar()

    def change_auto_interval(self, delta):
        self.auto_interval = max(1, self.auto_interval + delta)
        self.save_settings()
        if self.auto_timer.isActive():
            self.auto_timer.start(self.auto_interval * 1000)
        self.update_status_bar()

    def update_image(self):
        mapping = self.get_current_mapping()

        for slot_idx in range(self.visible_count):
            data_idx = mapping[slot_idx]
            label = self.image_labels[slot_idx]

            if self.image_paths[data_idx] and self.current_indices[data_idx] < len(self.image_paths[data_idx]):
                fname = self.image_paths[data_idx][self.current_indices[data_idx]]
                pixmap = QPixmap(fname)
                self.image_sizestr[data_idx] = f"{pixmap.width()}x{pixmap.height()}"
            else:
                pixmap = QPixmap()
                self.image_sizestr[data_idx] = ""

            imgsize = label.size()
            if not pixmap.isNull():
                label.setPixmap(pixmap.scaled(imgsize, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            else:
                label.clear()

            if self.image_paths[data_idx]:
                fname = self.image_paths[data_idx][self.current_indices[data_idx]]
                if fname.lower().endswith(".webp"):
                    self.webpmovies[slot_idx] = QMovie(fname)
                    label.setMovie(self.webpmovies[slot_idx])
                    self.webpmovies[slot_idx].setScaledSize(self.get_fit_size(QImageReader(fname).size(), label.size()))
                    self.webpmovies[slot_idx].start()
                else:
                    self.webpmovies[slot_idx] = None
            else:
                self.webpmovies[slot_idx] = None

            # 背景色も画像（データ）と一緒に移動するように変更
            label.setStyleSheet(BACK_COLORS[data_idx])

        self.update_status_bar()

    def update_status_bar(self):
        mapping = self.get_current_mapping()

        for slot_idx in range(self.visible_count):
            data_idx = mapping[slot_idx]
            label = self.status_labels[slot_idx]
            if self.image_paths[data_idx]:
                fpath = self.image_paths[data_idx][self.current_indices[data_idx]]
                imgpos = str(self.current_indices[data_idx] + 1).rjust(self.imagefiles_digits, " ")
                imgnum = str(len(self.image_paths[data_idx])).rjust(self.imagefiles_digits, " ")
                posinfo = f"[{imgpos}/{imgnum}] {self.image_sizestr[data_idx]}"
                fileinfo = f"{self.getParentDir(fpath)}/{os.path.basename(fpath)}"
                label.setText(f"{posinfo} {fileinfo}")
            else:
                label.setText(f"slot {slot_idx+1}")

        valid_titles = [f"[{slot_idx+1}: {self.getParentDir(self.image_paths[mapping[slot_idx]][self.current_indices[mapping[slot_idx]]])}/{os.path.basename(self.image_paths[mapping[slot_idx]][self.current_indices[mapping[slot_idx]]])}]" for slot_idx in range(self.visible_count) if self.image_paths[mapping[slot_idx]]]
        base_title = " - ".join(valid_titles) if valid_titles else WINDOW_TITLE

        status_suffix = f" [Auto: {self.auto_interval}s {'ON' if self.auto_timer.isActive() else 'OFF'}]"
        self.setWindowTitle(base_title + status_suffix)
        self.update()

    def navigate_images(self, step):
        moved = False
        for i in range(MAX_VIEW):
            if self.image_paths[i]:
                self.current_indices[i] = (self.current_indices[i] + step) % len(self.image_paths[i])
                moved = True

        if not moved:
            return

        self.update_image()

        target = -1
        for i in range(MAX_VIEW):
            if self.image_paths[i]:
                target = i
                break

        if target != -1 and len(self.image_paths[target]) > 1:
            if self.current_indices[target] == 0 and step == 1:
                self.play_wave(self.soundMoveTop)
            elif self.current_indices[target] == (len(self.image_paths[target]) - 1) and step == -1:
                self.play_wave(self.soundMoveEnd)

    def play_wave(self, file_name):
        file_path = os.path.join(self.pydir, file_name).replace("\\", "/")
        if not os.path.isfile(file_path): return
        sound = QSound(file_path)
        sound.play()
        while sound.isFinished() is False:
            app.processEvents()

    def get_image_files(self, directory):
        files = [os.path.join(directory, f).replace("\\", "/") for f in os.listdir(directory) if os.path.splitext(f)[1].lower() in SUPPORT_EXT]
        files = os_sorted(files)
        return files

    def get_slot_index_by_pos(self, pos: QPoint):
        width = self.width()
        if width <= 0 or self.visible_count <= 0:
            return 0
        slot_width = width / self.visible_count
        index = int(pos.x() // slot_width)
        return max(0, min(self.visible_count - 1, index))

    def toggleFitScreen(self):
        if self.fullscreen:
            return
        mapping = self.get_current_mapping()
        target = -1
        for slot_idx in range(self.visible_count):
            data_idx = mapping[slot_idx]
            if self.image_paths[data_idx]:
                target = data_idx
                break
        if target == -1:
            return

        if self.fitscreen < 0:
            self.fitscreen = 1
            self.screenWidth, self.screenHeight = self.width(), self.height()
            pixmap = QPixmap(self.image_paths[target][self.current_indices[target]])
            org_w, org_h = pixmap.width(), pixmap.height()

            correct_height = self.height() - self.centralWidget.height()

            # 現在のウィンドウが属するモニタ（画面）の有効領域を取得
            screen = QApplication.screenAt(self.pos())
            if screen is None:
                screen = QApplication.primaryScreen()
            max_w = screen.availableGeometry().width()

            # 全スロットを並べた場合の希望横幅
            desired_w = org_w * self.visible_count

            # モニタの画面幅を超える場合は、モニタ幅に収まるよう横幅を制限し、縦幅を等倍縮小する
            if desired_w > max_w:
                lw = max_w
                # 1スロットあたりの幅から、縮小された画像高さを逆算
                slot_w = max_w / self.visible_count
                lh = int(org_h * (slot_w / org_w))
            else:
                lw = desired_w
                lh = org_h

            lw = max(lw, 400)
            target_height = lh + correct_height

            self.resize(lw, target_height)
        else:
            self.fitscreen = -1
            self.resize(self.screenWidth, self.screenHeight)

        self.move_in_display()

    def toggleFullscreen(self):
        if self.fullscreen:
            self.showNormal()
            self.status_bar.show()
            self.setWindowFlags(self.windowFlags() & ~Qt.FramelessWindowHint)
        else:
            self.showFullScreen()
            self.status_bar.hide()
            self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint)
        self.fullscreen = not self.fullscreen
        self.show()
        self.update_image()

    def get_fit_size(self, size_org, size_target):
        scaled_width = size_target.width()
        scaled_height = int(size_org.height() * (scaled_width / size_org.width()))
        if scaled_height > size_target.height():
            scaled_height = size_target.height()
            scaled_width = int(size_org.width() * (scaled_height / size_org.height()))
        return QSize(scaled_width, scaled_height)

    def keyPressEvent(self, event):
        keyid = event.key()
        if event.modifiers() & Qt.ControlModifier:
            if keyid in {Qt.Key_W}:
                self.appexit()
        elif keyid in {Qt.Key_D, Qt.Key_Right}:
            self.navigate_images(1)
        elif keyid in {Qt.Key_A, Qt.Key_Left}:
            self.navigate_images(-1)
        elif keyid == Qt.Key_J:
            self.reconnect_gamepad()
        elif keyid in {Qt.Key_2, Qt.Key_3, Qt.Key_4, Qt.Key_5, Qt.Key_6, Qt.Key_7}:
            numsplit = (keyid - Qt.Key_2) + 2
            self.set_split_count(numsplit)
        # ZXCVBキー押下 (押し順ケア対応)
        elif keyid in {Qt.Key_Z, Qt.Key_X, Qt.Key_C, Qt.Key_V, Qt.Key_B, Qt.Key_N} and not event.isAutoRepeat():
            if keyid not in self.active_swap_keys:
                self.active_swap_keys.append(keyid)
                self.update_image()
        # 下キーまたはSキー押下でZキーと同じ（slot1と2の入替）
        elif keyid in {Qt.Key_S, Qt.Key_Down} and not event.isAutoRepeat():
            if Qt.Key_Z not in self.active_swap_keys:
                self.active_swap_keys.append(Qt.Key_Z)
                self.update_image()
        elif keyid == Qt.Key_T:
            self.toggle_auto_play()
        elif keyid == Qt.Key_BracketLeft:
            self.change_auto_interval(-1)
        elif keyid == Qt.Key_BracketRight:
            self.change_auto_interval(1)
        elif keyid in {Qt.Key_1, Qt.Key_F}:
            self.toggleFitScreen()
        elif keyid in {Qt.Key_Enter, Qt.Key_Return}:
            self.toggleFullscreen()
        elif keyid in {Qt.Key_Escape, Qt.Key_Q, Qt.Key_Slash, Qt.Key_Backslash}:
            self.appexit()

        elif Qt.Key_F1 <= keyid <= Qt.Key_F6:
            sizes = [
                (1024, 640),
                (1280, 800),
                (1600, 1000),
                (1920, 1200),
                (2560, 1600),
                (3200, 1800),
            ]
            num = keyid - Qt.Key_F1
            width, height = sizes[num]
            self.setWindowSize(width, height)
            return

        super().keyPressEvent(event)

    def setWindowSize(self, w, h):
        title_bar_height = self.frameGeometry().height() - self.geometry().height()
        status_bar_height = self.statusBar().height() if self.statusBar() else 0
        total_h = h + title_bar_height + status_bar_height
        self.resize(w, total_h)
        self.move_in_display()

    def move_in_display(self):
        screen_geometry = QApplication.desktop().availableGeometry(self)
        current_geo = self.frameGeometry()
        # 画面中央に配置する座標を計算
        x = screen_geometry.x() + (screen_geometry.width() - current_geo.width()) // 2
        y = screen_geometry.y() + (screen_geometry.height() - current_geo.height()) // 2
        # 画面内に収まるように位置を調整
        if x < screen_geometry.left():
            x = screen_geometry.left()
        elif x + current_geo.width() > screen_geometry.right():
            x = screen_geometry.right() - current_geo.width()
        if y < screen_geometry.top():
            y = screen_geometry.top()
        elif y + current_geo.height() > screen_geometry.bottom():
            y = screen_geometry.bottom() - current_geo.height()
        self.move(x, y)

    def keyReleaseEvent(self, event):
        keyid = event.key()
        if keyid in {Qt.Key_Z, Qt.Key_X, Qt.Key_C, Qt.Key_V, Qt.Key_B, Qt.Key_N} and not event.isAutoRepeat():
            if keyid in self.active_swap_keys:
                self.active_swap_keys.remove(keyid)
                self.update_image()
        elif keyid in {Qt.Key_Down, Qt.Key_S} and not event.isAutoRepeat():
            if Qt.Key_Z in self.active_swap_keys:
                self.active_swap_keys.remove(Qt.Key_Z)
                self.update_image()
        super().keyReleaseEvent(event)

    def resizeEvent(self, event):
        self.update_image()
        super().resizeEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        mapping = self.get_current_mapping()

        if len(urls) > 1:
            urls = urls[:self.visible_count]
            for slot_idx, url in enumerate(urls):
                if slot_idx >= self.visible_count: break
                data_idx = mapping[slot_idx]
                file_path = url.toLocalFile()
                if os.path.isfile(file_path):
                    if not any(file_path.lower().endswith(ext) for ext in SUPPORT_EXT):
                        continue
                    self.image_dirs[data_idx] = os.path.dirname(file_path)
                    self.image_paths[data_idx] = self.get_image_files(self.image_dirs[data_idx])
                    try:
                        self.current_indices[data_idx] = self.image_paths[data_idx].index(file_path)
                    except ValueError:
                        self.current_indices[data_idx] = 0
                elif os.path.isdir(file_path):
                    self.image_dirs[data_idx] = file_path
                    self.image_paths[data_idx] = self.get_image_files(self.image_dirs[data_idx])
                    self.current_indices[data_idx] = 0
        else:
            url = urls[0]
            file_path = url.toLocalFile()
            target_slot = self.get_slot_index_by_pos(self.mapFromGlobal(QCursor.pos()))
            data_idx = mapping[target_slot]

            if os.path.isfile(file_path):
                if any(file_path.lower().endswith(ext) for ext in SUPPORT_EXT):
                    self.image_dirs[data_idx] = os.path.dirname(file_path)
                    self.image_paths[data_idx] = self.get_image_files(self.image_dirs[data_idx])
                    try:
                        self.current_indices[data_idx] = self.image_paths[data_idx].index(file_path)
                    except ValueError:
                        self.current_indices[data_idx] = 0
            elif os.path.isdir(file_path):
                self.image_dirs[data_idx] = file_path
                self.image_paths[data_idx] = self.get_image_files(self.image_dirs[data_idx])
                self.current_indices[data_idx] = 0

        self.imagefiles_digits = 1
        for i in range(MAX_VIEW):
            if not self.image_paths[i]: continue
            digitslen = len(str(len(self.image_paths[i])))
            if self.imagefiles_digits < digitslen:
                self.imagefiles_digits = digitslen

        self.update_image()

    def wheelEvent(self, event):
        if event.angleDelta().y() > 0:
            self.navigate_images(-1)
        else:
            self.navigate_images(1)
        super().wheelEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.dragging = True
            self.last_pos = event.globalPos()
        elif event.button() == Qt.RightButton:
            if Qt.Key_Z not in self.active_swap_keys:
                self.active_swap_keys.append(Qt.Key_Z)
                self.update_image()

    def mouseMoveEvent(self, event):
        if self.dragging:
            delta = event.globalPos() - self.last_pos
            self.move(self.pos() + delta)
            self.last_pos = event.globalPos()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.dragging = False
        elif event.button() == Qt.RightButton:
            if Qt.Key_Z in self.active_swap_keys:
                self.active_swap_keys.remove(Qt.Key_Z)
                self.update_image()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.toggleFullscreen()
        super().mouseDoubleClickEvent(event)

    def closeEvent(self, event):
        self.stop_pad_repeat()
        if self.pad_timer.isActive():
            self.pad_timer.stop()
        if HAS_PYGAME and pygame.get_init():
            pygame.quit()
        self.save_settings()
        super().closeEvent(event)


if __name__ == '__main__':
    app = QApplication(sys.argv)
    viewer = CompareViewer()
    viewer.show()
    sys.exit(app.exec_())