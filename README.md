# SP Football Life / PES 2021 — Kitserver Manager

A single-file Python desktop GUI application (Tkinter + Pillow) for managing **SP Football Life** and **eFootball PES 2021** Kitserver (`kserv.lua`) kits — complete with auto-slot detection, live PNG preview, Top/Bottom player name placement, automatic `.ftex` backups, and one-click `PNG → DDS → FTEX` conversion.

Also includes **2048×2048 color-coded PES 2021 UV kit templates** designed for creating kits manually (Photoshop / Photopea / GIMP) or with AI image generation (such as Gemini).

---

## Features

1. **Select Team Folder** — Browse directly to any Kitserver team folder (e.g., `content/kit-server/Premier League/Arsenal`).
2. **Auto-Detect Existing Kits + Add New Slots**
   - Automatically scans `order.ini` / `order.txt`, `gk_order.ini` / `gk_order.txt`, and team subfolders (`p1`, `p2`, `p3`, `g1`, `g2`, etc.).
   - Detects the exact target `.ftex` filename from `config.txt` (`KitFile=`) or existing files in the slot folder.
   - Add new player (`p3`, `p4`, …) or goalkeeper (`g2`, `g3`, …) kit slots with one click.
3. **Upload & Live Preview PNG Template**
   - Browse or drag-and-drop `.png` kit templates onto the preview canvas.
   - Displays a scaled thumbnail over a checkerboard background, image metadata, and a resolution warning if the image is not `2048×2048`.
4. **Player Name Placement (`Top` vs `Bottom`)**
   - Toggle between **Top (Above Number)** (`NameY=15`, `BackNumberY=21`) and **Bottom (Below Number)** (`NameY=34`, `BackNumberY=13` — Bundesliga / lower-back style) with a live mini jersey-back preview.
   - Fine-tune `NameY` and `BackNumberY` spinboxes and save directly to `config.txt` (with or without re-converting a PNG).
5. **Auto-Convert & Install (`PNG → DDS → FTEX`)**
   - Safely backs up existing `.ftex` files (`<kit>.ftex.bak`) before replacing.
   - Converts `.png` → `.dds` via `texconv.exe -f BC3_UNORM -y` and `.dds` → single-file embedded PES 2021 `.ftex` via `FtexTool.exe -f 0`.
   - Automatically generates a valid `config.txt` and appends new slots to `order.ini` / `gk_order.ini`.
6. **Live Status Logs** — Timestamped, color-coded console logging every step.

---

## Included 2048×2048 UV Kit Templates (`templates/`)

| File | Description |
|---|---|
| `templates/pes2021_uv_color_labeled.png` | Color-coded 2048×2048 PES 2021 UV map with region labels, orientation notes (`UPRIGHT` vs `UPSIDE DOWN`), and exact dashed anchor boxes for Brand, Crest, Main Sponsor, Shorts & Socks logos. Ideal for **Gemini / AI kit generation**. |
| `templates/pes2021_uv_color_clean.png` | Pure pixel-exact color-coded UV zones with zero text labels. |
| `templates/pes2021_kit_template_2048x2048.png` | Clean plain white 2048×2048 base UV layout (`Collar 1`). |

---

## Installation & Setup

### 1. Install Python Dependencies
Requires **Python 3.8+** (with Tkinter included on standard Windows Python installers).

```powershell
pip install -r requirements.txt
```

*(If `tkinterdnd2` fails to install on your system, you can install Pillow alone with `pip install pillow` — the app will still work using click-to-browse.)*

### 2. Download External Conversion Tools
Place the required conversion executables inside the `tools/` folder next to `kitserver_manager.py`:

1. **`texconv.exe`** — Download from [Microsoft DirectXTex Releases](https://github.com/microsoft/DirectXTex/releases)
2. **`FtexTool.exe` + `ICSharpCode.SharpZipLib.dll`** — Download from [Atvaark/FtexTool Releases](https://github.com/Atvaark/FtexTool/releases) *(extract all files from the zip into `tools/` — requires v0.4.0+ for `-f 0` embedded PES 2021 `.ftex` support)*

Your folder layout should look like this:

```text
.
├── kitserver_manager.py
├── requirements.txt
├── templates/
│   ├── pes2021_kit_template_2048x2048.png
│   ├── pes2021_uv_color_clean.png
│   └── pes2021_uv_color_labeled.png
└── tools/
    ├── FtexTool.exe
    ├── ICSharpCode.SharpZipLib.dll
    └── texconv.exe
```

### 3. Run the App

```powershell
python kitserver_manager.py
```

When `texconv.exe` and `FtexTool.exe` are detected, the badge at the top-right turns green (**Tools Ready: texconv + FtexTool**).

---

## Using the Color-Coded Template with Gemini Image Generation

1. **Step 1 (Study the real jersey):** Upload reference photos of the real-life kit to Gemini and ask it to list all design details (colors, patterns, collar, sleeve cuffs, brand logo, crest, sponsor, shorts, socks) without generating yet.
2. **Step 2 (Generate the 2048×2048 UV sheet):** Attach `templates/pes2021_uv_color_labeled.png` and instruct Gemini to map every kit part onto its matching color zone (keeping the pink **Shirt Back** flipped 180° upside down, logos inside the dashed anchor boxes, flat unshaded 2D texture, and all guide text/boxes completely removed).
3. **Step 3 (Install into Kitserver):** Load the generated PNG into `kitserver_manager.py`, pick your slot and Top/Bottom player name placement, and click **Apply / Generate Kit**.

---

## Troubleshooting

- **Kit doesn't show up in-game:**
  - Check the log output after applying: a valid embedded PES 2021 `.ftex` should be **~1.5 MB** (`~1500 KB`), not `256 bytes`.
  - Verify your team ID and folder path are mapped (and not commented out with `#`) in Kitserver's root `map.txt`.
  - Confirm `lua.module = "kserv.lua"` is enabled in `sider.ini`.
- **Player name/number overlaps design:**
  - Leave the jersey back clean on the `.png` (the game renders names/numbers dynamically).
  - Use the **Player Name Placement (Back)** card in the app to switch between **Top** / **Bottom** or tweak `NameY` and `BackNumberY`, then click **Save Config**.

---

## Credits

- **DirectXTex (`texconv.exe`)** — Microsoft (MIT License)
- **FtexTool (`FtexTool.exe`)** — Atvaark (MIT License)
- **Kitserver (`kserv.lua`)** — zlac / juce & the PES / SP Football Life modding community
