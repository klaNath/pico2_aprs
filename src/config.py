"""ピン割り当てと動作設定(配線を変えたらここだけ直す)。

基板 hw/Pico_MicroSD_M10_Board_rev1.net(開発途中の rev1)の結線に合わせてある。
Pico 2 W に載せ替えても使えるよう、無線チップが使う GP23/GP24/GP25/GP29 と ADC3 は使わない。
    GP0  UART0 TX  -> GNSS (u-blox MAX-M10M) RXD
    GP1  UART0 RX  <- GNSS TXD
    GP2  PTT(無線機ボード J5-1 RF_TX)。GP3 と同じ PWM スライス 1 だが普通の GPIO 出力
    GP3  AFSK 送信音声(PWM、slice 1 B)-> 0 Ω -> 無線機ボード J5-2
    GP4/5 I2C0 SDA/SCL(無線機ボード J5。将来の Si5351 用)
    GP6  GNSS RESET_N(BBR を消すので通常は駆動しない)
    GP7  状態表示 LED(赤、D2)
    GP8  (未接続)455 kHz FM IF の入力(Si5351 モード用。リミッタの 0-3.3 V の方形波)
    GP9  microSD カード検出
    GP10-15 microSD(SPI: SCK GP10 / MOSI GP11 / MISO GP12 / CS GP15。DAT1/2 = GP13/14)
    GP16-20 LCD ST7789(SPI0: DC GP16 / CS GP17 / SCK GP18 / MOSI GP19、BL GP20)。
         LCD の RESET は Pico の RUN と共通(ソフトからは SWRESET で代用)
    GP21 外部スイッチ(J1)。内部プルアップ、GND に落とす = ビーコン送出オン。
         High(開放・断線・未接続を含む)= オフ(断線で送信しないように)。
         rev1 の J1 は 1 = 3.3V、2 = GP21、3 = GND(ネットリストは変更前のまま)。
         スイッチの向きが以前と同じになるよう、実物の配線をつなぎ替えて使う
    GP22 GNSS TIMEPULSE(PPS)。黄 LED(D2)も点く。SAFEBOOT_N と兼用なので駆動しない
    GP26 ADC0 受信音声(rev1 では周辺光センサの位置。次の改版で音声入力になる予定)
    GP27 ADC1 電源電圧の監視(rev1 では分圧抵抗が未実装)
"""

from micropython import const

# 動作モード(config_local.py で上書きする)
#   "tnc"     外付け TNC(既定)。無線機の音声出力を ADC(GP26)で受け、送信は PWM の音声(GP3)と
#             PTT(GP2)で行う。周波数と電波型式は無線機側で決まる
#   "si5351"  Si5351B を使うフル機能のトランシーバー(未完成)。ディスプレイにそう表示して何もしない
#             (受信・送信・GNSS・ビーコンは動かない。PTT は切ったまま)
MODE = "tnc"

PIN_AFSK_OUT = const(3)
PIN_PTT = const(2)
PIN_RX_ADC = const(26)
# Si5351 モード用(未完成。外付け TNC モードでは使わない)。455 kHz FM IF(hw.fm_if_rx)を
# PIO でエッジの時刻から復調する入力
PIN_RX_IF = const(8)
RX_IF_METHOD = "pll"  # "pll"(DPLL。乱れたエッジに強い)/ "count"(周期の逆数計数)
PIN_BEACON_SW = const(21)  # 内部プルアップ。Low(GND に落とす)でビーコン送出オン(未接続はオフ)
BEACON_SW_ON = 0
BEACON_SW_ON_MS = const(100)  # オンがこの時間続いたら有効(オフはすぐ)。RF・静電気での誤送出を防ぐ
PIN_STATUS_LED = const(7)

# 表示(ST7789 2.4 インチ 240x320、横長 320x240 で使う)。パネルを替えるときは LCD_PANEL を変える
LCD_PANEL = "st7789_320x240"  # hw.st7789.PANELS のキー(Pico Display Pack は "pico_display")
LCD_SPI = const(0)
PIN_LCD_SCK = const(18)
PIN_LCD_MOSI = const(19)
PIN_LCD_CS = const(17)
PIN_LCD_DC = const(16)
PIN_LCD_BL = const(20)
# SPI のクロックは周辺クロック(clk_peri、MicroPython の既定で 48 MHz)の 1/2 が上限。62.5 MHz を
# 指定しても実際は 24 MHz だった(2026-11-23 に print(spi) で実測。全画面の転送 61 ms)。
# 周辺クロックは UART(GNSS)と SD の SPI にも効くので上げない
LCD_BAUD = const(24_000_000)
BUTTONS = ()  # 画面操作のボタン(rev1 の基板には無い)。(A, B, X, Y) の GPIO 番号
# 画面のデザイン: "pipboy" = 単色の CRT 端末風(ui.pipctl。320x240 のパネルだけ。ボタンは使わない)、
# "classic" = 多色の従来の画面(ui.controller)。240x135 のパネルは常に classic
UI_STYLE = "pipboy"
UI_THEME = "green"  # pipboy の色: "green" / "amber"(ui.pipboy.THEMES)

# microSD(SPI1)
SD_SPI = const(1)
PIN_SD_SCK = const(10)
PIN_SD_MOSI = const(11)
PIN_SD_MISO = const(12)
PIN_SD_CS = const(15)
PIN_SD_DET = const(9)
# 受信の詳細ログ /sd/log/NNNN_aprs_detail.txt(復調器・音量・自局の GNSS の状態。core.logger)を作る。
# SD に書けるときだけ書く(カードが無い間の行は残らない)
SD_DETAIL_LOG = True

# GNSS(u-blox MAX-M10M)。UART0、ドライバは micropython-maxm10
GNSS_UART = const(0)
PIN_GNSS_TX = const(0)  # Pico から送る(モジュールの RXD)
PIN_GNSS_RX = const(1)  # Pico が受ける(モジュールの TXD)
PIN_GNSS_RESETN = const(6)
PIN_GNSS_PPS = const(22)
GNSS_BAUD = const(115200)

FS = const(19200)  # 送受信のサンプリング周波数(1200 baud x 16)
PWM_TOP = const(1023)  # PWM の分解能 10 bit、搬送波 150MHz / 1024 = 146.5 kHz
# PWM のフルスケールに対する振幅(後段の分圧で無線機のレベルに合わせる)。
# FT-818 のダミーロードでの実測(2026-11-15、アダプターのボリューム調整後): 0.15〜0.70 のどれも
# 復号でき、低い側は ALC が効かなくなる。周波数変位は正常で、0.70 が最良
TX_AMPLITUDE = 0.7
TX_DELAY_MS = const(300)  # PTT を入れてからデータまでのフラグ送出時間(無線機の立ち上がり待ち)
TX_TAIL_MS = const(30)
# 送信中は受信の復調を止める(送信音が受信回路に回り込み、自局のパケットを復号してしまうため)。
# 送信を終えてからさらにこの時間の入力を捨てる(無線機の送受切り替えの余韻)。
# デジピーターの中継はこれより後に前置フラグから始まるので、取りこぼさない
RX_MUTE_TAIL_MS = const(200)
# 送信波形のバッファの長さ(起動時に 1 回だけ確保して使い回す。1 ms あたり 38.4 バイト)。
# ビーコン(Mic-E、コメント付き)は約 0.7 秒。これより長いパケットは送れない
TX_BUFFER_MS = const(1500)
# FX.25(RS で誤り訂正を付ける)で送るか。内側が 128 バイトを超えるフレームは従来の AX.25 で送る。
# 送信時間は延びる(実測: Mic-E 相当で 715 ms → 913 ms、前置フラグ 300 ms を含む)。
# 相互運用は FT5D(AX.25 のみ)と Direwolf(FX.25)で確認済み。既定は従来どおり False
FX25_TX = False
# BLE(スマホからの設定変更と受信情報の読み取り。docs/ble-protocol.md)。外付け TNC モードだけで動く。
# 認証(LCD に出る 6 桁のパスキー)が済んだ接続だけが操作できる。BLE が起動できなくても局は動く
BLE_ENABLED = True
# BLE の広告は起動からこの秒数だけ(0 で制限なし)。過ぎたら広告をやめ、灰色のアイコンにする。
# そのとき接続中ならそのまま使え、切れたら電源を入れ直すまで見つからない
BLE_ADV_WINDOW_S = const(600)
PTT_ACTIVE_HIGH = True  # True: GP2 = 1 で送信(NPN/N-MOS で PTT 線を GND へ落とす回路)

# Own callsign. Never write it in the source (keeps it out of the public repository and
# prevents transmitting before it is configured). While None, core.txgate refuses to transmit.
# Provisional: until settings can be persisted across power cycles, set it in
# src/config_local.py, which is not tracked by git (see the end of this file; example in
# tools/config_local.example.py). Check the SSID and path as well before going on the air.
CALLSIGN = None
SSID = 7
TEST_CALL = "Q1TEST"  # 架空のコールサイン。PTT を入れない音声だけのデモで使う
TX_PATH = ("WIDE1-1", "WIDE2-1")
# Mic-E 以外のパケットの宛先(ソフトウェア識別子)。APZxxx は実験用に予約された範囲
TOCALL = "APZPI2"
SYMBOL = ("/", "[")  # シンボル表, シンボル(/[ = 人)

# ビーコン(Mic-E)。前回の位置から BEACON_MOVE_M 以上動き、速度が 2 ノット以上なら
# BEACON_MOVING_S ごと、そうでなければ BEACON_STILL_S ごと(下限は core/settings.py の ITEMS)。
# スイッチを入れて測位が取れたら最初の 1 回はすぐ送る
BEACON_MOVING_S = 90
BEACON_STILL_S = 600
BEACON_MOVE_M = 25.0
# 異常で再起動した直後は、最初のビーコンをこの秒数だけ待つ(再起動の繰り返しで送り続けないように)
BEACON_RESTART_HOLD_S = 90
# ビーコンの送り方。"auto" = 上の規則で自動に送る、"manual" = 自動では送らず、スマホ(BLE の
# beacon.send)の指示のときだけ送る。どちらのモードでも、送るにはビーコンスイッチがオンであること
BEACON_MODE = "auto"
# BLE の beacon.send は、前回の送信(自動・手動、dry run を含む)からこの秒数がたつまで受けない
BEACON_MANUAL_MIN_S = 10
BEACON_MESSAGE = 1  # aprs.mice.MESSAGES の番号(1 = En Route)
BEACON_COMMENT = b"Pico2 APRS"
# APRS メッセージ(core.messages、docs/ble-protocol.md §7.6)。送るのはスマホの msg.send と、
# 自局宛への ack。ビーコンと同じく、スイッチがオンでゲートが許可するときだけ送る
MSG_RETRY_S = (30, 60, 120, 240, 240)  # k 回目を送ってから次まで(最後は failed まで)の秒
MSG_GAP_MS = 3000  # 自局の送信(メッセージ・ack・自動のビーコン)どうしの最小の間隔
MSG_SHOW_S = 30  # 自局宛を受けたとき、LCD に全画面で出しておく秒数
# チャネルの使用中の判定(core.level.Channel、§7.9)。受信音声の実効値(dBFS)がこれ以上なら使用中
# (無線機のスケルチが開いている)。仮の値: スケルチを閉じた/開けた/信号を受けたときの値を
# 測ってから決める(起動中、10 秒ごとに USB に出る "rx level rms")
CH_BUSY_DB = -30
CH_IDLE_MS = 500  # 下回ってからこれだけたったら空き(スケルチテール)
CH_SLOT_MS = 1000  # 空いてから送るまでの乱数の待ちの上限
CH_BUSY_MAX_S = 30  # 使用中がこれだけ続いたら、スケルチが開きっぱなしとみなして送る
# 実際に電波を出すか。False の間はビーコンの時機の管理・画面・SD の記録(TX(dry) の印)だけ動き、
# PTT と音声は出さない。無線機の接続を確かめてから True にする。
# True でも、コールサインと周波数がそろわなければ core.txgate が拒否する
TX_ENABLED = False
# tx_demo で本物の PTT を入れるための明示フラグ(既定 None = 音声だけ)。無線機側で確定している
# 送信周波数(Hz)を書く。電波が出るので、ダミーロードをつないでオーナーが判断したときだけ設定する。
# tests/ はこの値を見ない(実機テストは常に偽のピンを使う)
BENCH_TX_HZ = None
# Si5351B(hw.si5351)。Si5351 モード(config.MODE = "si5351"、未完成)用。
# 出力の番号は未確定なので None。局にはまだ組み込んでいない
SI5351_I2C_ADDR = const(0x60)
SI5351_TX_CLK = None
SI5351_LO1_CLK = None
SI5351_I_CLK = None
SI5351_Q_CLK = None
# Provisional: low IF (tuning = signal + this). Value from lnatest; confirm the sign on hardware
SI5351_RX_OFFSET_HZ = 24_000
SI5351_APR = 240  # 仮: VCXO の引き込み幅(ppm)。生成例の値でデータシートの上限(+/-240)
SI5351_IDRV_LO1_MA = 8  # 仮: 出力の駆動電流(2、4、6、8 mA)。CBPro の生成例の値
SI5351_IDRV_IQ_MA = 8  # 仮
SI5351_IDRV_TX_MA = 8  # 仮
SI5351_XTAL_CL_PF = 8  # 仮: 水晶の内部負荷容量(6、8、10 pF)。CBPro の生成例の値
# レジスタ 9。0x00 = OEB ピンが出力を制御する(オーナー決定 2026-11-05)。ピンは 0 ohm で GND につなぐ
SI5351_OEB_MASK = 0x00

# 仮: このマシンだけの設定(git 管理外)。上の値を上書きする
try:
    from config_local import *  # noqa: F403  # pyright: ignore
except ImportError:
    pass
