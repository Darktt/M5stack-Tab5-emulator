# Tab5 唯讀 MCP 與事件同步

[回到 README](README.md) · [架構與 Roadmap](ARCHITECTURE.md)

平常照原本方式開啟 `Start` 即可。一般啟動器不載入 MCP SDK，也不開啟唯讀連線。若要讓 AI 查詢正在執行的程式，請選 **Attach**。

## 安裝選用套件

在專案目錄下執行。使用獨立的 Python 虛擬環境，移除 `.venv-mcp` 不會影響模擬器。已在 macOS 使用 Python 3.14 測試。

**macOS 和 Linux**

```sh
python3 -m venv .venv-mcp
.venv-mcp/bin/python -m pip install -r adapters/mcp_server/requirements.txt
```

**Windows PowerShell**

```powershell
py -3 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install -r adapters\mcp_server\requirements.txt
```

## Attach 到瀏覽器使用的模擬器

1. 在專案目錄執行 `python3 -B server.py --mcp-readonly`，Windows 用 `py -3 -B server.py --mcp-readonly`。使用這次新開的網頁。若 Windows 找不到編譯器，請先把安裝器使用的 `C:\msys64\ucrt64\bin` 加入這個終端機的 PATH。
2. 在支援 stdio 的 MCP 用戶端新增伺服器。下方是採用 `mcpServers` 格式的範例。把三處 `/path/to/Tab5` 換成專案的絕對路徑。Windows 可使用正斜線，並將執行檔改為 `.venv-mcp/Scripts/python.exe`。
3. 連線後，在網頁執行可信任的程式。可請 AI「用 tab5_get_status 讀取目前觸控位置、加速度和 G54 電位」。瀏覽器連線後，待機時也能查詢面板輸入。停止程式會釋放觸控並清除輸出。尚未初始化的空白裝置會回傳空的 GPIO 和 `null` 感測資料。
4. 離開 MCP 用戶端會保留網頁和程式。要關閉唯讀介面，在執行服務的終端機按 Ctrl+C。重新啟動服務後須讓用戶端重新連線。

```json
{
  "mcpServers": {
    "tab5": {
      "command": "/path/to/Tab5/.venv-mcp/bin/python",
      "args": [
        "-B",
        "/path/to/Tab5/tab5_mcp.py",
        "--attach",
        "/path/to/Tab5/.tab5-mcp.json"
      ]
    }
  }
}
```

**Launch** 可用來測試連線和查詢環境。移除最後兩個參數 `--attach` 和檔案路徑，即可啟動獨立的空白裝置。這個模式不開啟網頁，沒有執行中的程式，也不會自動搜尋本機的編輯器。

## 可查詢的資料

| 工具 | 資源 | 內容 |
| --- | --- | --- |
| `tab5_list_devices` | `tab5://device/info` | 本次連線唯一授權的虛擬裝置 |
| `tab5_get_capabilities` | `tab5://device/capabilities` | C++ 編譯器、Python 執行環境及唯讀限制 |
| `tab5_get_status` | `tab5://runtime/status`、`tab5://hardware/touch`、`tab5://hardware/imu` | 工具一次取得執行狀態、觸控、IMU 和 GPIO。加速度單位為 g，角速度為 °/s |
| `tab5_get_events` | 依工作階段與序號查詢 | 讀取新事件、最新快照與下一次查詢的游標 |
| `tab5_list_gpio` | `tab5://hardware/gpio` | 瀏覽器設定的輸入與程式最近輸出的電位。未出現的腳位不能推定為 LOW |
| `tab5_get_display_info` | `tab5://display/info` | 虛擬螢幕解析度與方向 |

## 事件同步與重連

**用 MCP 追蹤變化**

1. 呼叫 `tab5_get_status`，記下回傳的 `session_id` 和 `cursor`。
2. 將這兩個值分別傳入 `tab5_get_events` 的 `session_id` 和 `after`。回傳的 `events` 依序號排列，只包含指定序號之後的變化。沒有新事件時，陣列為空。
3. 處理完這批資料才保存新的 `cursor`。如果 stdio 用戶端重啟，重新 Attach 到同一服務後可接續查詢。MCP 使用主動查詢，不會自行推送通知。
4. 核心只在記憶體保留最近 128 筆事件。若游標過期或超前，`reset` 為 `true`，請以回傳的 `snapshot` 和 `cursor` 重新建立狀態，期間的短暫動作無法還原。模擬器重啟會產生新的工作階段，舊 ID 會被拒絕。

每筆事件帶有 `session_id`、`device_id`、`seq`、Unix 時間 `time`、`source`、`type`、版本與相關的 `run_id`。可觀察草稿變更、GPIO、IMU、觸控、執行開始與結束、編譯或執行錯誤、應用網站啟停。編輯事件僅通知版本，錯誤事件僅提供類別與原因。應用網站事件不含網址。

**用兩個分頁操作**

將同一個本機網址開在兩個分頁。瀏覽器透過帶有編輯器憑證的 `POST /events` 接收 SSE，每 5 秒可收到事件或心跳。中斷時以 0.5 至 8 秒的間隔重試，透過 `Last-Event-ID` 續接。畫面依照快照更新，只有編輯器可以透過 `POST /draft/read` 另取草稿。此機制不會重播 Canvas 繪圖或程式日誌。

| 版本 | 用途 | 過期時的處理 |
| --- | --- | --- |
| `code_revision` | 兩種語言、檔名和選取語言共用一份草稿。儲存時帶入 `base` | HTTP 409，暫停自動儲存並開放比較。選用本頁版本時會再次核對比較時的版本 |
| `input_revision` | 面板送出 `X-Input-Revision`，涵蓋 GPIO 配置、電位、IMU 與觸控 | HTTP 409，套用最新面板並提示重試 |
| `state_revision` | 追蹤執行狀態與硬體變化 | 程式輸出不會造成輸入或草稿的寫入衝突 |

事件、面板與版本只在目前服務存活期間有效。草稿仍可跨重啟保留。從檔案開啟 HTML、使用不同服務埠或另開一份服務都不會共用事件串流。

## 資料與權限

- 唯讀介面使用獨立的 127.0.0.1 連接埠與隨機憑證。請保護 `.tab5-mcp.json`，只將路徑提供給信任的用戶端。持有此檔案即可在服務存活期間再次連線。請勿將內容貼到對話或提交到 Git。
- 每份專案同時只能發佈一個 Attach 連線檔。若服務異常終止留下檔案，先確認舊服務已結束，再移除該檔案。
- MCP 不提供原始碼、草稿、應用設定、輸出日誌、截圖或檔案操作。也不能編譯、執行、停止程式或改變硬體輸入。這些限制只適用於這個 MCP 介面。瀏覽器啟動的程式仍具有目前使用者的本機權限。

## 開發檢查點

在專案目錄執行以下測試。Windows 將 Python 路徑換成上方 PowerShell 版本。

```sh
python3 -B -m unittest discover -s tests -v
.venv-mcp/bin/python -B -m unittest discover -s adapters/mcp_server/tests -v
```

| Roadmap | 本次範圍 | 待完成 |
| --- | --- | --- |
| 0–1 | 確認基準，抽出執行管理、應用網站生命週期和選檔存檔。測試可直接呼叫核心 | 原生選檔視窗需手動驗證 |
| 2 | 硬體與草稿同步、事件續接、快照復原及版本衝突處理 | 結構化錯誤定位與顯示畫面事件 |
| 3 | 分開編輯器與唯讀授權，預設建立獨立空白裝置 | 逐一撤銷授權、應用資料隔離及作業系統層級的執行限制 |
| 4 | stdio、Launch、Attach、6 個工具與 7 個資源 | API 文件資源、腳位圖及各平台選用安裝器 |

尚未啟用階段 5 的 AI 寫入及執行功能。
