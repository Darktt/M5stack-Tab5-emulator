# Tab5 固定顯示測試圖

使用一般啟動器開啟模擬器。把 `DisplayTestPattern.ino` 或 `main.py` 的內容貼入對應語言的編輯器，按下執行。兩者都會畫出相同的 RGB 色塊、重疊白圓、跨畫面邊界的圖形及一行白色文字。C++ 範例呼叫 `std::exit(0)` 結束模擬器產生的迴圈，供畫面驗證使用。

## 無瀏覽器產生影格

在專案根目錄執行。以下使用 macOS／Linux 指令。Windows 請以 `py -3` 建立環境，再使用 `.venv\Scripts\python.exe`。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install 'Pillow>=10.1'
.venv/bin/python -B - <<'PY'
from pathlib import Path
from emulator.core.state import DEFAULT_INPUT
from emulator.hardware.display import FrameBuffer
from emulator.runtime.manager import RuntimeManager

root = Path.cwd()
fixtures = root / "examples" / "DisplayTestPattern"
with RuntimeManager(root, mode="temporary") as runtime:
    for language, name in (("cpp", "DisplayTestPattern.ino"), ("py", "main.py")):
        frame = FrameBuffer(language)
        cursor = runtime.snapshot()["cursor"]
        runtime.run(language, (fixtures / name).read_text(encoding="utf-8"),
                    DEFAULT_INPUT, frame.feed)
        stopped = runtime.events.read(cursor, runtime.snapshot)["events"][-1]
        if stopped["data"]["reason"] != "completed":
            raise RuntimeError(stopped)
        Path(f"display-{language}.png").write_bytes(frame.png())
PY
```

每次執行建立新的 1280 × 720 RGB888 影格，初始為黑色。座標原點在左上角，固定橫向。無頭圓形以像素中心取樣，文字使用 Pillow 內建字型及和 Canvas 相同的基線偏移。圓形邊緣和文字字形可能與瀏覽器預覽不同。一般啟動流程無須安裝 Pillow。
