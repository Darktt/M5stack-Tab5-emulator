# GPIO 與六軸 IMU 情境重播

[scenario.json](scenario.json) 定義初始輸入、七個預期輸出及 14 個操作步驟。[Arduino C++](HardwareScenario.ino) 與 [MicroPython](main.py) 各在新的 Docker 沙箱內重播兩輪。腳位只用於模擬器測試。

| 輸入 | 虛擬輸出 | 輸出 HIGH 的條件 |
| --- | --- | --- |
| G53 | G54 | G53 為 HIGH |
| 加速度 X、Y、Z | G46、G47、G48 | 各軸分別為 X > 0.5、Y < −0.5、Z > 1.5 g |
| 角速度 X、Y、Z | G49、G50、G51 | 各軸分別為 X < −20、Y > 20、Z < −20 °/s |

完成 [Docker 與 Pillow 設定](../../README.md#無頭命令列) 後，在專案根目錄執行以下 macOS／Linux 指令。這會同時重跑觸控情境。

```sh
TAB5_TEST_SANDBOX=1 .venv/bin/python -B -m unittest discover -s tests -p 'test_*_scenario.py' -v
```

初始輸出全部為 LOW。每步改變一組輸入，核對輸入快照與版本後，從該動作的游標等待同一輪程式產生的 GPIO 跳變，預設每次最多 3 秒。收到事件後再核對七個輸出的快照。各軸先測試量程端點，再回到比較門檻，確認等於門檻時回到 LOW。

負向案例會故意等待已過期的 LOW 電位，確認 800 毫秒後回報步驟、腳位、預期值、實際值與逾時。另驗證非法電位、寫入輸出腳及超出 IMU 量程時，輸入和版本保持原值。每輪都依容器名稱檢查啟動與移除，包含預期失敗的案例。

這份測試只涵蓋指定的離散輸入與閾值反應。未驗證多組輸入同時變化、感測器取樣時序或實機電氣特性。
