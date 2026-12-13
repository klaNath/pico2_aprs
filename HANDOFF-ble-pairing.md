# 引き継ぎ: BLE ペアリング(2026-11-17 時点)

ブランチ `radio-interface-schematic`。最後のコミットは `8eaf5b0`(BLE を局に統合)。以下の変更は**未コミット**。

## 1. いまの状態

- 実機には**修正版ファームウェア v3** が書き込み済み(BOOTSEL で書いたもの)。
  - `\\wsl$\Ubuntu-24.04\home\kazusa\firmware-pairing-v3.uf2`
  - 同じものが `~/micropython/ports/rp2/build-RPI_PICO2_W_ROMFS2/firmware.uf2`
  - v2(crypto 修正前)、debug(BTstack のログ入り。ログは UART に出るので USB では見えない)も `~` にあるが不要。
- フラッシュの局は**以前の release 版(BLE なし)**。電源投入で BLE を動かすには `dev.py release` が要る(ユーザーの確認が必要)。
- デバイスの `/ble_bonds.json` には、試験に使った Android とのボンド(SC、MITM 付き)と ER/IR がある。

## 2. 実機で確認したこと(Android の nRF Connect、v3)

| 試験 | 結果 |
|---|---|
| LE Secure Connections のパスキーでペアリング(LCD の 6 桁) | 成功、BONDED |
| ボンドの保存(SMER、SMIR、BTD\x03 = 相手の 60 バイト、BTC\x13 = CCCD) | 正しく保存。中身を解析して確認(識別アドレス、IRK、LTK、鍵 16、auth、sc) |
| 認証された接続で status の定期送信(5 秒ごと)と hello の往復 | 成功 |
| 電源投入後、ソフトリセット後の再接続 | パスキーなしで認証 |

nRF Connect の注意: Bond は**接続中に**押す。RX への書き込みは **BYTE ARRAY**(TEXT にすると 16 進の文字列がそのまま送られ、改行もないので行が終わらない)。hello は `7B226F70223A2268656C6C6F222C226964223A317D0A`。

## 3. 今回見つけて直した不具合

- **ソフトリセット後に、ボンドした相手と再接続できない**(v2 まで)。MicroPython の `deinit_stack()` が `btstack_crypto_deinit()` を呼ばない。`btstack_crypto_init()` は初期化済みの印で早く戻るので、HCI ハンドラ(`hci_init` の memset で消える)を登録し直さず、状態も戻さない。そのため AES と乱数が止まり、RPA の解決ができず LTK 要求に否定応答を返す。電源投入直後の最初の起動では成功するので気づきにくい。v3 で修正。上流(MicroPython)に報告する価値あり(敵対的レビューで確認済み)。
- 調べ方のメモ: IRQ ハンドラの中の `print` は失われることがある(最初、鍵の照会が無いように見えて誤診しかけた)。IRQ の中では記録だけして、ループで表示する。

## 4. 未コミットの変更(コミットはユーザーの指示があってから)

- ファームウェア: `hw/micropython/btstack-pairing.patch`(WSL のツリーの `git diff -- extmod/btstack/ extmod/modbluetooth.c`)、`hw/micropython/README.md`、`hw/RPI_PICO2_W_ROMFS2/`(ボード設定。ユーザーが置いたもの)
  - WSL のツリーの `ports/rp2/mpconfigport.h` の ROMFS 1 MB の変更は、以前からのユーザーの変更でパッチに含めない
- `src/hw/ble.py`: 1 回目のレビューの修正(保存の取りこぼし、forget_all は停止中だけで ER/IR を残す、失敗時にパスキーを消す、IRQ を try/except、stop の順序)と、2 回目のレビューの修正(上限で消す鍵は ER/IR を除き CCCD から)
- `src/station.py`: `start_ble()` の前にウォッチドッグを `STARTUP_MS` で張り直してフィード(GNSS の探索 + BLE の起動で 16 秒を超えないように)
- `tests/test_ble.py`(テストを追加)、`tools/ble_cli.py`(新規)、`requirements-dev.txt`(bleak)、`docs/ble-control.md`
- 検査: `dev.py lint` OK、`test --host` 243 件 OK。実機の `dev.py test` は 1 回目のレビュー修正の後に 256 件 OK(**2 回目の修正の後はまだ流していない**)

## 4b. 2026-11-17 の続き(2 回目のセッション)

- 電源投入直後の BLE 起動時間: `active(True)` 1 回目 842 ms、2 回目以降 20 ms、`active(False)` 0 ms。ウォッチドッグ 16 秒に対して十分。
- 実機テスト 257 件 OK(2 回目のレビュー修正の後)。
- `test --host` が時々落ちた(`test_si5351.test_tx_settle_wait_replaces_lock_detection`)。Windows の `time.monotonic` の分解能が 15.6 ms のため。`tools/host_test.py` の ticks を `perf_counter_ns` に替えた。
- ユーザーの指示で `test_si5351` を止めた(si5351 モードが未完成のため)。`tests/_runner.py` にモジュール単位の `SKIP = "理由"` を追加。実装を進めるときは `tests/test_si5351.py` の `SKIP` を消して復活させる。
- `dev.py release` 済み(ユーザー確認済み)。BLE 付きで起動、`[ble] advertising as PicoAPRS-2574`。約 2 分の間、ウォッチドッグのリセットなし。空きメモリは 200k から 40k ののこぎり波(GC の周期で正常)。
- release 版でスマホ(nRF Connect)からパスキーなしで再接続でき、status も届いた(ユーザー確認)。
- コミット済み: `76d6983`(BLE ペアリングとファームウェアのパッチ)、`3c7ed3c`(テスト基盤)。下の 5. の 1〜4 は完了。
- 残り: 下の 5. の「残り」。`tests/test_ui.py`(コミット `8eaf5b0`)に自局のコールサインが 4 か所あり、架空の値に替えるかユーザーに相談中。

## 4c. Windows + bleak の確認(2026-11-17、同じ日の続き)

- `tools/ble_cli.py pair` は `a.accept(pin)` が pywinrt 3.x で TypeError。`accept_with_pin(pin)` に直して PAIRED(未コミット)。
  再接続はパスキーなしで認証され、hello/get/stations/set/schema が通った。
- **Windows の GATT が止まる**: 2 回目の「複数の通知を返す要求」の途中で、通知が届かなくなる。以後 Windows は本機の ATT を処理しない
  (本機は MTU 交換に応答しているのに Windows の MTU は 23 のまま。30 秒で Windows が切断)。Bluetooth の無線を入れ直すまで直らない。
  本機の再起動や USB の抜き差しでは直らない。
- 実験(本機 `src/_ble_lab.py` は一時ファイル、PC 側はスクラッチパッドの lab_pc.py / lab.sh / bt_toggle.py):
  - 60 バイト x 1 通知の要求を 60 回: 通る
  - 244 x 5 通知(big)、20 バイト x 56 通知(tiny)、200 x 10(burst): どれも 1 回目は全部届き、2 回目の途中で止まる
  - 通知の間に 50 ms 空けても、購読後 10 秒待ってから始めても同じ。接続パラメータの更新(IRQ 27)は出ない
  - **Android(nRF Connect)では MTU 23 でも 517 でも、2 回目以降も全部届く** → 本機の送信は正常。Windows 側(アダプター/ドライバー)の問題
  - PC のアダプターは Bluetooth 4.0(ユーザー談)。MTU を 23 に抑えても止まる(1 回目の 102 通知のうち 70 しか届かず、
    行の途中が欠けた)。MTU を抑える回避策は効かない。次は BT 5.x の USB ドングルで同じ試験をする
- コミット済み: `d3f0d12`(remote の IndexError)、`28bc3c0`(NOTIFY_MAX、ble_cli の accept_with_pin)、
  その次のコミット(ble-protocol.md 0.3、ble-control.md §7)。ドングルの用意に時間がかかるので Windows の件は保留(U8)
- 無線の入れ直しは WinRT の Radios API でできる(bt_toggle.py。PC の Bluetooth 機器が一度切れる)
- 本機側で見つけて直したもの(未コミット): `core/remote.py` の `_flush` で、write の中で切断の IRQ が来ると `IndexError`
  (BLE が止まる)。テスト追加済み。`hw/ble.py` の `NOTIFY_MAX = 244`(原因ではなかった。残すか要相談)
- 調べたファームウェアの気になる点: pico-sdk 2.3.0 の `cyw43_btbus_write()` が `cybt_hci_write_buf()` の
  `CYBT_ERR_QUEUE_FULL` を無視して 0 を返す(リングバッファ 4 KB が満杯だとパケットを黙って捨てる)。今回の原因ではなさそう(Android で再現しない)

## 5. 次にやること(この順)

1. **電源投入後の最初の BLE 起動時間を測る**(ユーザーに USB の抜き差しを頼み、その直後に実行):
   ```
   python tools/dev.py exec "
   import time, bluetooth
   r = []
   for i in range(3):
       b = bluetooth.BLE()
       t = time.ticks_ms(); b.active(True); r.append(time.ticks_diff(time.ticks_ms(), t))
       t = time.ticks_ms(); b.active(False); r.append(time.ticks_diff(time.ticks_ms(), t))
   print('[meas]', r)
   " -t 120
   ```
   ソフトリセット後は `active(True)` が 20 ms、`Ble.start()` が 34 ms、`Ble.stop()` が 73 ms だった。電源投入直後は CYW43 に BT のファームウェアを読み込むので長いかもしれない。数秒かかるなら、ウォッチドッグの張り直し(station.py)で足りるか見直す。BT の初期化失敗の時間切れは 15 秒(modbluetooth_btstack.c)。
2. 実機テスト `python tools/dev.py test` を流す。
3. ユーザーの確認を得て `python tools/dev.py release`。そのあと電源投入で局が BLE 付きで起動し、ウォッチドッグでリセットしないか、スマホから再接続できるかを確かめる(`dev.py monitor --reset -s 20` で起動の出力を見る)。
4. ユーザーの指示でコミット。
5. 残り: Windows で `tools/ble_cli.py` のペアリング確認、作業 6(BLE 動作中の受信性能、ペアリング時の ECC の計算による停止時間)、作業 7(settings.set のフラッシュ書き込みによる停止)、docs/ble-protocol.md の未決事項(U3)の更新、上流への報告の検討。

## 6. レビューで「直さない」と決めたもの

- BTstack の `le_device_db_tlv.c:213` が fetch の結果を見ない(上流。影響は上書きの枠がずれる程度)
- IRQ の中で Ctrl-C を受けるとハンドラが外れる(USB 接続中だけ)
- 平文 JSON の LTK(USB に触れる人は何でもできる)、ソフトウェア ECC の停止(作業 6 で測る)、Make のポート(btstack.mk)未対応
