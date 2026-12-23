# Tab5 觸控與畫面更新測試

Arduino C++ 和 MicroPython 範例都在座標 `[480, 800) × [280, 440)` 畫出一個紅色按鈕。點按按鈕中心 `(640, 360)` 後，按鈕應變成綠色。按住時只切換一次，下次點按再切換回紅色。

## 瀏覽器 Canvas

在一般模擬器中選擇 Arduino C++ 或 MicroPython，貼入 `TouchDisplayTest.ino` 或 `main.py`，按下「執行」。等紅色按鈕出現後擷取 Canvas，再點按按鈕中心。按鈕變綠後擷取第二張影格並停止程式。兩張影格的差異應只出現在 320 × 160 的按鈕區域。

## Docker 沙箱與 MCP

先完成 [AI 沙箱設定](../../doc/MCP.md#ai-沙箱)，再於專案根目錄執行以下測試。這個範例使用 macOS／Linux 的虛擬環境路徑。

```sh
TAB5_TEST_SANDBOX=1 .venv-mcp/bin/python -B -m unittest \
  adapters.mcp_server.tests.test_ai.SandboxTests.test_ai_touch_updates_display -v
```

測試透過 MCP 啟動實際容器，等待該輪執行的第一筆 `display.updated` 並擷取 PNG。接著在按鈕中心點按 150 毫秒，從點按回傳的事件游標繼續查詢，等到下一張影格再擷取 PNG。測試會核對執行與影格編號、按鈕的 RGB 值、全畫面差分範圍，以及兩種語言的 PNG 像素。

比對 Canvas 與無頭畫面時，以點按前後的差分和按鈕區域像素為準。靜態標籤的字形會隨繪圖環境而異。

## 獨立 CLI

[無頭命令列](../../README.md#無頭命令列) 提供兩種語言的執行指令。CLI 測試會在 Docker 中驗證點按前後的 PNG、影格資訊和按鈕的像素變化。

```sh
TAB5_TEST_SANDBOX=1 .venv/bin/python -B -m unittest discover -s tests -p test_cli.py -v
```

## 階段 7 雙語情境重播

[scenario.json](scenario.json) 保存按鈕區域、初始 RGB、每張畫面的等待上限及兩次點按的座標、持續時間和預期 RGB。兩個範例共用同一份情境。完成 [Docker 與 Pillow 設定](../../README.md#無頭命令列) 後，從專案根目錄執行以下測試。

```sh
TAB5_TEST_SANDBOX=1 .venv/bin/python -B -m unittest discover -s tests -p test_touch_scenario.py -v
```

- 每種語言各重播兩輪，每輪使用新的沙箱工作階段。初始按鈕應為紅色，第一次點按變綠，第二次恢復紅色。每步從按下時的事件游標等待同一輪的畫面更新，核對影格編號遞增、整個按鈕的顏色及全畫面的差分範圍。兩次操作之間留 100 毫秒讓程式讀到放開狀態。
- 兩個負向測試都在記憶體中修改情境副本。第一步改點 `(0, 0)` 應回報等待畫面逾時，第二步改為期待藍色應回報按鈕顏色不符。測試核對失敗的語言、步驟及原因。
- 每輪確認該工作容器確實存在，結束時依容器名稱查詢 Docker，包含已停止的容器。清理失敗會讓測試失敗。圖像只在記憶體比對。

本情境針對靜態按鈕範例，使用固定橫向尺寸和精確 RGB。持續重繪的程式可能在觸控生效前就發布下一張畫面。情境檔供本測試讀取，沒有新增外部命令或 MCP 工具。
