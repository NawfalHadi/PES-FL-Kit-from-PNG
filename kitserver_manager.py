#!/usr/bin/env python3
"""
SP Football Life / PES 2021 Kitserver Manager
---------------------------------------------
Single-file desktop GUI application for managing Kitserver team kits:
  1. Browse & select a Kitserver team folder (e.g. kit-server/Arsenal)
  2. Auto-detect existing kit slots from order.ini, gk_order.ini, and subfolders
     + Add new kit slots (e.g. p3, p4, g2)
  3. Browse or drag-and-drop a .png kit template with live thumbnail preview
     and 2048x2048 resolution warning
  4. Backup existing .ftex -> .ftex.bak, convert .png -> .dds (texconv.exe) ->
     .ftex (FtexTool.exe), generate default config.txt for new slots, and
     update order.ini / gk_order.ini
  5. Live color-coded status log console

Dependencies:
  - Python 3.8+ (Tkinter included)
  - Pillow:        pip install pillow
  - tkinterdnd2:   pip install tkinterdnd2   (optional, enables OS drag-and-drop)

External tools expected in ./tools/ next to this script:
  - tools/texconv.exe
  - tools/FtexTool.exe
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    print("Error: Pillow is required. Install it with: pip install pillow")
    sys.exit(1)

# Optional drag-and-drop support via tkinterdnd2
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    HAS_DND = True
except ImportError:
    DND_FILES = None
    TkinterDnD = None
    HAS_DND = False


# ---------------------------------------------------------------------------
# Constants & Styling
# ---------------------------------------------------------------------------

APP_VERSION = "0.1.0-beta.1"
APP_TITLE = f"SP Football Life / PES 2021 — Kitserver Manager v{APP_VERSION}"
RECOMMENDED_SIZE = (2048, 2048)
PREVIEW_BOX_SIZE = 280

# PES 2021 / SP Football Life Kitserver (kserv) back name & number presets
# Top (Above Number): standard layout  |  Bottom (Below Number): Bundesliga / lower-back layout
NAME_PLACEMENT_PRESETS = {
    "top": {"label": "Top (Above Number)", "name_y": 15, "back_number_y": 21},
    "bottom": {"label": "Bottom (Below Number)", "name_y": 34, "back_number_y": 13},
}

COLORS = {
    "bg": "#141820",
    "panel": "#1c222d",
    "panel_alt": "#232b38",
    "border": "#2e3848",
    "text": "#e6edf3",
    "muted": "#8b949e",
    "accent": "#2f81f7",
    "accent_hover": "#388bfd",
    "success": "#2ea043",
    "success_hover": "#3fb950",
    "warn_bg": "#3b2e10",
    "warn_fg": "#f0b429",
    "error": "#f85149",
    "log_bg": "#0d1117",
}

SLOT_LABELS = {
    "p1": "Home",
    "p2": "Away",
    "p3": "3rd",
    "p4": "4th",
    "p5": "5th",
    "p6": "6th",
    "g1": "GK Home",
    "g2": "GK Away",
    "g3": "GK 3rd",
    "g4": "GK 4th",
}

VALID_SLOT_RE = re.compile(r"^[A-Za-z0-9_-]+$")


# ---------------------------------------------------------------------------
# Data Model & Kitserver Helpers
# ---------------------------------------------------------------------------

@dataclass
class KitSlot:
    name: str
    is_gk: bool
    is_new: bool = False
    in_order_ini: bool = False
    has_folder: bool = False
    has_config: bool = False
    has_ftex: bool = False
    ftex_stem: str = ""

    @property
    def label(self) -> str:
        low = self.name.lower()
        if low in SLOT_LABELS:
            return SLOT_LABELS[low]
        if self.is_gk:
            return "GK"
        if low.startswith("p"):
            return "Player"
        return "Custom"

    @property
    def status_text(self) -> str:
        if self.is_new:
            return "New Slot"
        if self.has_ftex and self.has_config:
            return "Ready"
        if self.has_ftex:
            return "No config.txt"
        if self.has_folder:
            return "No .ftex"
        return "Order only"

    @property
    def target_ftex_name(self) -> str:
        stem = self.ftex_stem or self.name
        return f"{stem}.ftex"


def is_gk_slot(slot_name: str) -> bool:
    return slot_name.lower().startswith("g")


def read_order_ini(ini_path: Path) -> List[str]:
    """Parse order.ini or gk_order.ini and return ordered kit slot names."""
    if not ini_path.is_file():
        return []
    slots: List[str] = []
    try:
        text = ini_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";") or line.startswith("#") or line.startswith("["):
            continue
        # Strip inline comments if present
        for sep in (";", "#"):
            if sep in line:
                line = line.split(sep, 1)[0].strip()
        if line and line not in slots:
            slots.append(line)
    return slots


def append_to_order_ini(ini_path: Path, slot_name: str) -> bool:
    """Append slot_name to order.ini / gk_order.ini if not already present.
    Returns True if the file was modified, False if slot was already listed.
    """
    existing = read_order_ini(ini_path)
    if any(s.lower() == slot_name.lower() for s in existing):
        return False

    if ini_path.is_file():
        content = ini_path.read_text(encoding="utf-8", errors="ignore")
        needs_newline = len(content) > 0 and not content.endswith(("\n", "\r"))
        prefix = "\n" if needs_newline else ""
        with ini_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{prefix}{slot_name}\n")
    else:
        ini_path.write_text(f"{slot_name}\n", encoding="utf-8")
    return True


AUX_FTEX_SUFFIXES = (
    "_back",
    "_chest",
    "_leg",
    "_name",
    "_name_ex",
    "_srm",
    "_nrm",
    "_mask",
    "_bump",
)


def resolve_order_file(team_dir: Path, is_gk: bool) -> Path:
    """Return existing order.ini/order.txt (or gk_order.ini/gk_order.txt), defaulting to .ini."""
    base = "gk_order" if is_gk else "order"
    for ext in (".ini", ".txt"):
        candidate = team_dir / f"{base}{ext}"
        if candidate.is_file():
            return candidate
    return team_dir / f"{base}.ini"


def read_kitfile_from_config(config_path: Path) -> Optional[str]:
    """Read KitFile=... (or Kit=/ShirtFile=) value from a slot's config.txt if present."""
    if not config_path.is_file():
        return None
    try:
        text = config_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";") or line.startswith("#"):
            continue
        if "=" in line:
            key, val = line.split("=", 1)
            if key.strip().lower() in ("kitfile", "kit", "shirtfile"):
                for sep in (";", "#"):
                    if sep in val:
                        val = val.split(sep, 1)[0]
                val = val.strip().strip('"').strip("'")
                if val.lower().endswith(".ftex"):
                    val = val[:-5]
                return val or None
    return None


def find_existing_main_ftex(slot_dir: Path) -> Optional[str]:
    """Find an existing main kit .ftex stem in slot_dir, ignoring font/number/normal maps."""
    if not slot_dir.is_dir():
        return None
    candidates: List[Path] = []
    for f in sorted(slot_dir.glob("*.ftex"), key=lambda p: p.name.lower()):
        stem_l = f.stem.lower()
        if any(stem_l.endswith(sfx) for sfx in AUX_FTEX_SUFFIXES):
            continue
        candidates.append(f)
    if len(candidates) == 1:
        return candidates[0].stem
    for f in candidates:
        if f.stem.lower() == "kit":
            return f.stem
    return candidates[0].stem if candidates else None


def read_name_placement_from_config(config_path: Path) -> Tuple[str, int, int]:
    """Read NameY and BackNumberY from config.txt and infer 'top' vs 'bottom'."""
    default_top = NAME_PLACEMENT_PRESETS["top"]
    name_y = default_top["name_y"]
    back_y = default_top["back_number_y"]

    if config_path.is_file():
        try:
            text = config_path.read_text(encoding="utf-8", errors="ignore")
            for raw_line in text.splitlines():
                line = raw_line.strip()
                if not line or line.startswith(";") or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                for sep in (";", "#"):
                    if sep in val:
                        val = val.split(sep, 1)[0]
                key_l = key.strip().lower()
                val_s = val.strip()
                if key_l in ("namey", "namever") and val_s.lstrip("-").isdigit():
                    name_y = int(val_s)
                elif key_l in ("backnumbery", "backnumbersver") and val_s.lstrip("-").isdigit():
                    back_y = int(val_s)
        except OSError:
            pass

    placement = "bottom" if name_y > back_y else "top"
    return placement, name_y, back_y


def update_config_name_placement(config_path: Path, name_y: int, back_number_y: int) -> None:
    """Update NameY and BackNumberY in an existing config.txt while preserving all other settings."""
    text = config_path.read_text(encoding="utf-8", errors="ignore")
    lines = text.splitlines()
    new_lines: List[str] = []
    found_name_y = False
    found_back_y = False

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(";") or stripped.startswith("#") or "=" not in raw_line:
            new_lines.append(raw_line)
            continue

        key, rest = raw_line.split("=", 1)
        key_l = key.strip().lower()
        # Preserve inline comment if present
        comment = ""
        for sep in (";", "#"):
            if sep in rest:
                idx = rest.index(sep)
                comment = "  " + rest[idx:].strip()
                break

        if key_l in ("namey", "namever"):
            new_lines.append(f"{key.strip()}={name_y}{comment}")
            found_name_y = True
        elif key_l in ("backnumbery", "backnumbersver"):
            new_lines.append(f"{key.strip()}={back_number_y}{comment}")
            found_back_y = True
        else:
            new_lines.append(raw_line)

    if not found_name_y:
        new_lines.append(f"NameY={name_y}")
    if not found_back_y:
        new_lines.append(f"BackNumberY={back_number_y}")

    config_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def generate_default_config(
    slot_name: str,
    is_gk: bool,
    name_y: int = 15,
    back_number_y: int = 21,
) -> str:
    """Return a valid default PES 2021 / SP Football Life Kitserver (kserv) config.txt."""
    low = slot_name.lower()
    desc = SLOT_LABELS.get(low, "GK Kit" if is_gk else slot_name.upper())
    return (
        f"; Generated by Kitserver Manager on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"; Description={desc}\n"
        f"\n"
        f"; shirt parameters\n"
        f"ShortSleevesModel=1\n"
        f"ShirtModel=144\n"
        f"Collar=1\n"
        f"TightKit=0\n"
        f"ShirtPattern=0\n"
        f"WinterCollar=1\n"
        f"LongSleevesType=62\n"
        f"\n"
        f"; shirt - back side\n"
        f"Name=0\n"
        f"NameShape=0\n"
        f"NameY={name_y}\n"
        f"NameSize=15\n"
        f"BackNumberY={back_number_y}\n"
        f"BackNumberSize=13\n"
        f"BackNumberSpacing=1\n"
        f"\n"
        f"; shirt - front side\n"
        f"ChestNumberX=5\n"
        f"ChestNumberY=5\n"
        f"ChestNumberSize=14\n"
        f"\n"
        f"; shorts parameters\n"
        f"ShortsModel=2\n"
        f"ShortsNumberSide=0\n"
        f"ShortsNumberX=9\n"
        f"ShortsNumberY=10\n"
        f"ShortsNumberSize=9\n"
        f"\n"
        f"; texture files\n"
        f"KitFile={slot_name}\n"
        f"BackNumbersFile=\n"
        f"ChestNumbersFile=\n"
        f"LegNumbersFile=\n"
        f"NameFontFile=\n"
        f"\n"
        f"; kit colors\n"
        f"ShirtColor1=#FFFFFF\n"
        f"ShirtColor2=#000000\n"
        f"UndershirtColor=#FFFFFF\n"
        f"ShortsColor=#000000\n"
        f"SocksColor=#000000\n"
    )


def scan_team_folder(team_dir: Path) -> List[KitSlot]:
    """Scan order.ini/order.txt, gk_order.ini/gk_order.txt, and subfolders to detect all kit slots."""
    player_order = read_order_ini(resolve_order_file(team_dir, is_gk=False))
    gk_order = read_order_ini(resolve_order_file(team_dir, is_gk=True))

    ordered_names: List[Tuple[str, bool, bool]] = []
    seen_lower: set[str] = set()

    for name in player_order:
        low = name.lower()
        if low not in seen_lower:
            seen_lower.add(low)
            ordered_names.append((name, is_gk_slot(name), True))

    for name in gk_order:
        low = name.lower()
        if low not in seen_lower:
            seen_lower.add(low)
            ordered_names.append((name, True, True))

    # Discover additional subfolders not listed in order.ini / gk_order.ini
    extra_dirs: List[Path] = []
    try:
        for entry in sorted(team_dir.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            if entry.name.startswith("."):
                continue
            low = entry.name.lower()
            if low in seen_lower:
                continue
            looks_like_slot = (
                re.match(r"^[pg]\d+", low) is not None
                or (entry / "config.txt").is_file()
                or any(entry.glob("*.ftex"))
            )
            if looks_like_slot:
                extra_dirs.append(entry)
    except OSError:
        pass

    for entry in extra_dirs:
        seen_lower.add(entry.name.lower())
        ordered_names.append((entry.name, is_gk_slot(entry.name), False))

    slots: List[KitSlot] = []
    for name, gk_flag, in_ini in ordered_names:
        slot_dir = team_dir / name
        has_folder = slot_dir.is_dir()
        config_path = slot_dir / "config.txt"
        has_config = config_path.is_file()

        # Determine target .ftex stem:
        # 1) Honor explicit KitFile=... in config.txt first (what kserv.lua loads)
        # 2) Else check <slot_name>.ftex
        # 3) Else check existing main kit .ftex (e.g. u0101p1.ftex or kit.ftex)
        # 4) Fallback to <slot_name>
        cfg_kitfile = read_kitfile_from_config(config_path) if has_config else None
        if cfg_kitfile:
            ftex_stem = cfg_kitfile
            has_ftex = (slot_dir / f"{cfg_kitfile}.ftex").is_file()
        elif (slot_dir / f"{name}.ftex").is_file():
            ftex_stem = name
            has_ftex = True
        else:
            detected_stem = find_existing_main_ftex(slot_dir)
            if detected_stem:
                ftex_stem = detected_stem
                has_ftex = True
            else:
                ftex_stem = name
                has_ftex = False

        slots.append(
            KitSlot(
                name=name,
                is_gk=gk_flag,
                is_new=False,
                in_order_ini=in_ini,
                has_folder=has_folder,
                has_config=has_config,
                has_ftex=has_ftex,
                ftex_stem=ftex_stem,
            )
        )

    return slots


def suggest_next_slot_name(existing_slots: List[KitSlot], is_gk: bool) -> str:
    prefix = "g" if is_gk else "p"
    existing_lower = {s.name.lower() for s in existing_slots}
    idx = 1
    while f"{prefix}{idx}" in existing_lower:
        idx += 1
    return f"{prefix}{idx}"


def create_checkerboard(size: int, tile: int = 12) -> Image.Image:
    """Create a subtle dark checkerboard image to display PNG transparency."""
    img = Image.new("RGB", (size, size), "#1a202c")
    draw = ImageDraw.Draw(img)
    for y in range(0, size, tile):
        for x in range(0, size, tile):
            if (x // tile + y // tile) % 2 == 0:
                draw.rectangle([x, y, x + tile - 1, y + tile - 1], fill="#242c3a")
    return img


def parse_dnd_paths(raw_data: str) -> List[str]:
    """Parse TkDND drop payload (handles braced paths with spaces on Windows)."""
    paths: List[str] = []
    i = 0
    n = len(raw_data)
    while i < n:
        while i < n and raw_data[i].isspace():
            i += 1
        if i >= n:
            break
        if raw_data[i] == "{":
            end = raw_data.find("}", i + 1)
            if end == -1:
                paths.append(raw_data[i + 1 :])
                break
            paths.append(raw_data[i + 1 : end])
            i = end + 1
        else:
            end = i
            while end < n and not raw_data[end].isspace():
                end += 1
            paths.append(raw_data[i:end])
            i = end
    return paths


# ---------------------------------------------------------------------------
# Add New Kit Slot Dialog
# ---------------------------------------------------------------------------

class AddSlotDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, existing_slots: List[KitSlot]):
        super().__init__(parent)
        self.title("Add New Kit Slot")
        self.configure(bg=COLORS["panel"])
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.existing_slots = existing_slots
        self.result: Optional[Tuple[str, bool]] = None

        self.kind_var = tk.StringVar(value="player")
        self.name_var = tk.StringVar(
            value=suggest_next_slot_name(existing_slots, is_gk=False)
        )

        self._build_ui()
        self.update_idletasks()
        self._center_over_parent(parent)
        self.name_entry.focus_set()
        self.name_entry.select_range(0, tk.END)
        self.bind("<Return>", lambda _e: self._on_ok())
        self.bind("<Escape>", lambda _e: self.destroy())

    def _build_ui(self) -> None:
        pad = tk.Frame(self, bg=COLORS["panel"], padx=18, pady=16)
        pad.pack(fill="both", expand=True)

        tk.Label(
            pad,
            text="Create New Kit Slot",
            font=("Segoe UI", 12, "bold"),
            fg=COLORS["text"],
            bg=COLORS["panel"],
        ).pack(anchor="w")

        tk.Label(
            pad,
            text="Choose kit type and slot folder name (e.g. p3, p4, g2).",
            font=("Segoe UI", 9),
            fg=COLORS["muted"],
            bg=COLORS["panel"],
        ).pack(anchor="w", pady=(2, 12))

        type_frame = tk.Frame(pad, bg=COLORS["panel"])
        type_frame.pack(fill="x", pady=(0, 10))

        for val, text in (("player", "Player Kit (order.ini)"), ("gk", "Goalkeeper Kit (gk_order.ini)")):
            rb = tk.Radiobutton(
                type_frame,
                text=text,
                value=val,
                variable=self.kind_var,
                command=self._on_kind_change,
                bg=COLORS["panel"],
                fg=COLORS["text"],
                selectcolor=COLORS["panel_alt"],
                activebackground=COLORS["panel"],
                activeforeground=COLORS["text"],
                font=("Segoe UI", 9),
            )
            rb.pack(side="left", padx=(0, 14))

        tk.Label(
            pad,
            text="Slot Name:",
            font=("Segoe UI", 9, "bold"),
            fg=COLORS["text"],
            bg=COLORS["panel"],
        ).pack(anchor="w")

        self.name_entry = tk.Entry(
            pad,
            textvariable=self.name_var,
            font=("Segoe UI", 10),
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
        )
        self.name_entry.pack(fill="x", ipady=5, pady=(4, 14))

        btn_row = tk.Frame(pad, bg=COLORS["panel"])
        btn_row.pack(fill="x")

        tk.Button(
            btn_row,
            text="Cancel",
            command=self.destroy,
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            activebackground=COLORS["border"],
            activeforeground=COLORS["text"],
            relief="flat",
            padx=14,
            pady=6,
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side="right", padx=(8, 0))

        tk.Button(
            btn_row,
            text="Add Slot",
            command=self._on_ok,
            bg=COLORS["accent"],
            fg="#ffffff",
            activebackground=COLORS["accent_hover"],
            activeforeground="#ffffff",
            relief="flat",
            padx=16,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        ).pack(side="right")

    def _on_kind_change(self) -> None:
        is_gk = self.kind_var.get() == "gk"
        self.name_var.set(suggest_next_slot_name(self.existing_slots, is_gk=is_gk))
        self.name_entry.select_range(0, tk.END)

    def _on_ok(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning("Invalid Slot Name", "Please enter a slot name.", parent=self)
            return
        if not VALID_SLOT_RE.match(name):
            messagebox.showwarning(
                "Invalid Slot Name",
                "Use only letters, numbers, underscores, or hyphens (e.g. p3, p4, g2, p1-ucl).",
                parent=self,
            )
            return
        if any(s.name.lower() == name.lower() for s in self.existing_slots):
            messagebox.showwarning(
                "Slot Already Exists",
                f"Kit slot '{name}' already exists in this team folder.",
                parent=self,
            )
            return
        is_gk = self.kind_var.get() == "gk"
        self.result = (name, is_gk)
        self.destroy()

    def _center_over_parent(self, parent: tk.Misc) -> None:
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        w = self.winfo_width()
        h = self.winfo_height()
        x = px + max(0, (pw - w) // 2)
        y = py + max(0, (ph - h) // 2)
        self.geometry(f"+{x}+{y}")


# ---------------------------------------------------------------------------
# Main Application
# ---------------------------------------------------------------------------

BaseTk = TkinterDnD.Tk if HAS_DND else tk.Tk


class KitserverManagerApp(BaseTk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1060x810")
        self.minsize(920, 720)
        self.configure(bg=COLORS["bg"])

        # Paths & state (supports both running as .py script and PyInstaller --onefile .exe)
        if getattr(sys, "frozen", False):
            self.script_dir = Path(sys.executable).resolve().parent
            bundle_dir = Path(getattr(sys, "_MEIPASS", self.script_dir))
        else:
            self.script_dir = Path(__file__).resolve().parent
            bundle_dir = self.script_dir

        external_tools = self.script_dir / "tools"
        bundled_tools = bundle_dir / "tools"
        if (external_tools / "texconv.exe").is_file() and (external_tools / "FtexTool.exe").is_file():
            self.tools_dir = external_tools
        elif (bundled_tools / "texconv.exe").is_file() and (bundled_tools / "FtexTool.exe").is_file():
            self.tools_dir = bundled_tools
        else:
            self.tools_dir = external_tools

        self.texconv_path = self.tools_dir / "texconv.exe"
        self.ftextool_path = self.tools_dir / "FtexTool.exe"

        # Apply custom window icon if available
        for icon_candidate in (bundle_dir / "assets" / "app_icon.ico", self.script_dir / "assets" / "app_icon.ico"):
            if icon_candidate.is_file():
                try:
                    self.iconbitmap(str(icon_candidate))
                except tk.TclError:
                    pass
                break

        self.team_dir: Optional[Path] = None
        self.slots: List[KitSlot] = []
        self.slot_map: Dict[str, KitSlot] = {}
        self.selected_slot: Optional[KitSlot] = None

        self.png_path: Optional[Path] = None
        self.png_size: Optional[Tuple[int, int]] = None
        self.preview_photo: Optional[ImageTk.PhotoImage] = None
        self.is_busy = False

        # Player name back placement state (Top vs Bottom)
        default_top = NAME_PLACEMENT_PRESETS["top"]
        self.name_placement_var = tk.StringVar(value="top")
        self.name_y_var = tk.IntVar(value=default_top["name_y"])
        self.back_number_y_var = tk.IntVar(value=default_top["back_number_y"])

        self._configure_ttk_style()
        self._build_ui()
        self._draw_placement_preview()
        self._check_tools_on_startup()

    # ------------------------------------------------------------------
    # Styling & Layout
    # ------------------------------------------------------------------

    def _configure_ttk_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            "Kit.Treeview",
            background=COLORS["panel_alt"],
            foreground=COLORS["text"],
            fieldbackground=COLORS["panel_alt"],
            borderwidth=0,
            rowheight=28,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Kit.Treeview.Heading",
            background=COLORS["panel"],
            foreground=COLORS["muted"],
            borderwidth=0,
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Kit.Treeview",
            background=[("selected", COLORS["accent"])],
            foreground=[("selected", "#ffffff")],
        )
        style.map(
            "Kit.Treeview.Heading",
            background=[("active", COLORS["panel_alt"])],
        )

    def _build_ui(self) -> None:
        # Top Header
        header = tk.Frame(self, bg=COLORS["panel"], padx=16, pady=12)
        header.pack(fill="x")

        title_col = tk.Frame(header, bg=COLORS["panel"])
        title_col.pack(side="left")

        tk.Label(
            title_col,
            text=f"SP Football Life / PES 2021 Kitserver Manager  (v{APP_VERSION})",
            font=("Segoe UI", 14, "bold"),
            fg=COLORS["text"],
            bg=COLORS["panel"],
        ).pack(anchor="w")

        tk.Label(
            title_col,
            text="Auto-detect kit slots, preview PNG templates, and convert PNG → DDS → FTEX",
            font=("Segoe UI", 9),
            fg=COLORS["muted"],
            bg=COLORS["panel"],
        ).pack(anchor="w")

        self.tools_badge = tk.Label(
            header,
            text="Checking tools...",
            font=("Segoe UI", 8, "bold"),
            fg=COLORS["muted"],
            bg=COLORS["panel_alt"],
            padx=10,
            pady=5,
        )
        self.tools_badge.pack(side="right", anchor="center")

        # Step 1: Team Folder Bar
        folder_bar = tk.Frame(self, bg=COLORS["bg"], padx=16, pady=10)
        folder_bar.pack(fill="x")

        tk.Label(
            folder_bar,
            text="1. Team Folder:",
            font=("Segoe UI", 10, "bold"),
            fg=COLORS["text"],
            bg=COLORS["bg"],
        ).pack(side="left", padx=(0, 10))

        self.team_path_var = tk.StringVar(value="No team folder selected...")
        self.team_entry = tk.Entry(
            folder_bar,
            textvariable=self.team_path_var,
            state="readonly",
            readonlybackground=COLORS["panel"],
            fg=COLORS["text"],
            font=("Segoe UI", 9),
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        self.team_entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))

        self.refresh_btn = tk.Button(
            folder_bar,
            text="Refresh",
            command=self._refresh_team_folder,
            state="disabled",
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            activebackground=COLORS["border"],
            activeforeground=COLORS["text"],
            disabledforeground=COLORS["muted"],
            relief="flat",
            padx=12,
            pady=6,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        self.refresh_btn.pack(side="right", padx=(6, 0))

        self.browse_team_btn = tk.Button(
            folder_bar,
            text="Browse Team Folder",
            command=self._browse_team_folder,
            bg=COLORS["accent"],
            fg="#ffffff",
            activebackground=COLORS["accent_hover"],
            activeforeground="#ffffff",
            relief="flat",
            padx=14,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        self.browse_team_btn.pack(side="right")

        # Main Two-Column Content
        body = tk.Frame(self, bg=COLORS["bg"], padx=16)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=5, uniform="cols")
        body.columnconfigure(1, weight=6, uniform="cols")
        body.rowconfigure(0, weight=1)

        # ---- Left Column: Step 2 (Kit Slots) ----
        left_card = tk.Frame(
            body,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=14,
            pady=12,
        )
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        left_top = tk.Frame(left_card, bg=COLORS["panel"])
        left_top.pack(fill="x", pady=(0, 8))

        tk.Label(
            left_top,
            text="2. Kit Slots",
            font=("Segoe UI", 11, "bold"),
            fg=COLORS["text"],
            bg=COLORS["panel"],
        ).pack(side="left")

        self.add_slot_btn = tk.Button(
            left_top,
            text="+ Add New Kit Slot",
            command=self._add_new_slot,
            state="disabled",
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            activebackground=COLORS["accent"],
            activeforeground="#ffffff",
            disabledforeground=COLORS["muted"],
            relief="flat",
            padx=10,
            pady=4,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        self.add_slot_btn.pack(side="right")

        tree_wrap = tk.Frame(left_card, bg=COLORS["panel"])
        tree_wrap.pack(fill="both", expand=True)

        self.slot_tree = ttk.Treeview(
            tree_wrap,
            columns=("slot", "label", "status"),
            show="headings",
            selectmode="browse",
            style="Kit.Treeview",
        )
        self.slot_tree.heading("slot", text="Slot", anchor="w")
        self.slot_tree.heading("label", text="Role", anchor="w")
        self.slot_tree.heading("status", text="Status", anchor="w")
        self.slot_tree.column("slot", width=90, minwidth=70)
        self.slot_tree.column("label", width=120, minwidth=90)
        self.slot_tree.column("status", width=110, minwidth=85)

        tree_scroll = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.slot_tree.yview)
        self.slot_tree.configure(yscrollcommand=tree_scroll.set)
        self.slot_tree.pack(side="left", fill="both", expand=True)
        tree_scroll.pack(side="right", fill="y")
        self.slot_tree.bind("<<TreeviewSelect>>", self._on_slot_selected)

        # Selected Slot Details Box
        self.slot_info_var = tk.StringVar(
            value="Select a team folder to auto-detect existing kits."
        )
        slot_info_box = tk.Label(
            left_card,
            textvariable=self.slot_info_var,
            justify="left",
            anchor="w",
            font=("Consolas", 8),
            fg=COLORS["muted"],
            bg=COLORS["panel_alt"],
            padx=10,
            pady=8,
        )
        slot_info_box.pack(fill="x", pady=(10, 0))

        # Player Name Placement Card (Top vs Bottom)
        placement_card = tk.Frame(
            left_card,
            bg=COLORS["panel_alt"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=10,
            pady=8,
        )
        placement_card.pack(fill="x", pady=(10, 0))

        pl_header = tk.Frame(placement_card, bg=COLORS["panel_alt"])
        pl_header.pack(fill="x", pady=(0, 6))

        tk.Label(
            pl_header,
            text="Player Name Placement (Back)",
            font=("Segoe UI", 9, "bold"),
            fg=COLORS["text"],
            bg=COLORS["panel_alt"],
        ).pack(side="left")

        self.save_placement_btn = tk.Button(
            pl_header,
            text="Save Config",
            command=self._save_placement_only,
            state="disabled",
            bg=COLORS["panel"],
            fg=COLORS["text"],
            activebackground=COLORS["accent"],
            activeforeground="#ffffff",
            disabledforeground=COLORS["muted"],
            relief="flat",
            padx=8,
            pady=2,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
        )
        self.save_placement_btn.pack(side="right")

        pl_body = tk.Frame(placement_card, bg=COLORS["panel_alt"])
        pl_body.pack(fill="x")

        pl_controls = tk.Frame(pl_body, bg=COLORS["panel_alt"])
        pl_controls.pack(side="left", fill="both", expand=True)

        for key in ("top", "bottom"):
            rb = tk.Radiobutton(
                pl_controls,
                text=NAME_PLACEMENT_PRESETS[key]["label"],
                value=key,
                variable=self.name_placement_var,
                command=self._on_placement_preset_change,
                bg=COLORS["panel_alt"],
                fg=COLORS["text"],
                selectcolor=COLORS["panel"],
                activebackground=COLORS["panel_alt"],
                activeforeground=COLORS["text"],
                font=("Segoe UI", 9),
                anchor="w",
            )
            rb.pack(anchor="w")

        coords_row = tk.Frame(pl_controls, bg=COLORS["panel_alt"])
        coords_row.pack(fill="x", pady=(6, 0))

        tk.Label(
            coords_row,
            text="NameY:",
            font=("Consolas", 8),
            fg=COLORS["muted"],
            bg=COLORS["panel_alt"],
        ).pack(side="left")

        self.name_y_spin = tk.Spinbox(
            coords_row,
            from_=0,
            to=39,
            width=4,
            textvariable=self.name_y_var,
            command=self._on_custom_coords_change,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            buttonbackground=COLORS["border"],
            insertbackground=COLORS["text"],
            relief="flat",
            font=("Consolas", 9),
        )
        self.name_y_spin.pack(side="left", padx=(4, 12))
        self.name_y_spin.bind("<KeyRelease>", lambda _e: self._on_custom_coords_change())

        tk.Label(
            coords_row,
            text="BackNumberY:",
            font=("Consolas", 8),
            fg=COLORS["muted"],
            bg=COLORS["panel_alt"],
        ).pack(side="left")

        self.back_y_spin = tk.Spinbox(
            coords_row,
            from_=0,
            to=29,
            width=4,
            textvariable=self.back_number_y_var,
            command=self._on_custom_coords_change,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            buttonbackground=COLORS["border"],
            insertbackground=COLORS["text"],
            relief="flat",
            font=("Consolas", 9),
        )
        self.back_y_spin.pack(side="left", padx=(4, 0))
        self.back_y_spin.bind("<KeyRelease>", lambda _e: self._on_custom_coords_change())

        # Mini live visual jersey-back preview
        self.placement_canvas = tk.Canvas(
            pl_body,
            width=84,
            height=82,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        self.placement_canvas.pack(side="right", padx=(10, 0))

        # ---- Right Column: Step 3 (PNG Upload & Preview) + Step 4 (Apply) ----
        right_card = tk.Frame(
            body,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=14,
            pady=12,
        )
        right_card.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        right_top = tk.Frame(right_card, bg=COLORS["panel"])
        right_top.pack(fill="x", pady=(0, 8))

        tk.Label(
            right_top,
            text="3. Kit PNG Template & Preview",
            font=("Segoe UI", 11, "bold"),
            fg=COLORS["text"],
            bg=COLORS["panel"],
        ).pack(side="left")

        self.clear_png_btn = tk.Button(
            right_top,
            text="Clear",
            command=self._clear_png,
            state="disabled",
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            activebackground=COLORS["border"],
            activeforeground=COLORS["text"],
            disabledforeground=COLORS["muted"],
            relief="flat",
            padx=10,
            pady=4,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        self.clear_png_btn.pack(side="right", padx=(6, 0))

        self.browse_png_btn = tk.Button(
            right_top,
            text="Browse PNG...",
            command=self._browse_png,
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            activebackground=COLORS["accent"],
            activeforeground="#ffffff",
            relief="flat",
            padx=10,
            pady=4,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        self.browse_png_btn.pack(side="right")

        # Preview / Drop Zone
        self.drop_frame = tk.Frame(
            right_card,
            bg=COLORS["panel_alt"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            height=PREVIEW_BOX_SIZE + 16,
        )
        self.drop_frame.pack(fill="both", expand=True)
        self.drop_frame.pack_propagate(False)

        drop_hint = (
            "Drag & drop a .PNG kit here\nor click to browse"
            if HAS_DND
            else "Click here to browse for a .PNG kit\n(Install 'tkinterdnd2' to enable drag & drop)"
        )
        self.preview_label = tk.Label(
            self.drop_frame,
            text=drop_hint,
            font=("Segoe UI", 10),
            fg=COLORS["muted"],
            bg=COLORS["panel_alt"],
            cursor="hand2",
            justify="center",
        )
        self.preview_label.pack(fill="both", expand=True, padx=8, pady=8)
        self.preview_label.bind("<Button-1>", lambda _e: self._browse_png())

        if HAS_DND:
            for widget in (self.drop_frame, self.preview_label):
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_file_drop)

        # PNG Metadata
        self.png_meta_var = tk.StringVar(value="No PNG loaded.")
        tk.Label(
            right_card,
            textvariable=self.png_meta_var,
            font=("Consolas", 8),
            fg=COLORS["muted"],
            bg=COLORS["panel"],
            anchor="w",
        ).pack(fill="x", pady=(8, 4))

        # Resolution Warning Banner (shown only when resolution != 2048x2048)
        self.warn_label = tk.Label(
            right_card,
            text="",
            font=("Segoe UI", 9, "bold"),
            fg=COLORS["warn_fg"],
            bg=COLORS["warn_bg"],
            anchor="w",
            justify="left",
            padx=10,
            pady=6,
            wraplength=440,
        )
        # Packed dynamically when needed

        # Apply / Generate Button
        self.apply_btn = tk.Button(
            right_card,
            text="Apply / Generate Kit",
            command=self._apply_kit,
            state="disabled",
            bg=COLORS["success"],
            fg="#ffffff",
            activebackground=COLORS["success_hover"],
            activeforeground="#ffffff",
            disabledforeground="#8fa895",
            relief="flat",
            pady=10,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        )
        self.apply_btn.pack(fill="x", pady=(8, 0))

        # ---- Bottom Panel: Step 5 (Status Logs) ----
        log_card = tk.Frame(self, bg=COLORS["bg"], padx=16, pady=12)
        log_card.pack(fill="x")

        log_header = tk.Frame(log_card, bg=COLORS["bg"])
        log_header.pack(fill="x", pady=(0, 4))

        tk.Label(
            log_header,
            text="Status Logs",
            font=("Segoe UI", 10, "bold"),
            fg=COLORS["text"],
            bg=COLORS["bg"],
        ).pack(side="left")

        tk.Button(
            log_header,
            text="Clear Log",
            command=self._clear_log,
            bg=COLORS["panel_alt"],
            fg=COLORS["muted"],
            activebackground=COLORS["border"],
            activeforeground=COLORS["text"],
            relief="flat",
            padx=8,
            pady=2,
            font=("Segoe UI", 8),
            cursor="hand2",
        ).pack(side="right")

        self.log_text = scrolledtext.ScrolledText(
            log_card,
            height=9,
            bg=COLORS["log_bg"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            font=("Consolas", 9),
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            state="disabled",
            wrap="word",
        )
        self.log_text.pack(fill="x")
        self.log_text.tag_configure("INFO", foreground=COLORS["text"])
        self.log_text.tag_configure("SUCCESS", foreground="#3fb950")
        self.log_text.tag_configure("WARN", foreground=COLORS["warn_fg"])
        self.log_text.tag_configure("ERROR", foreground=COLORS["error"])
        self.log_text.tag_configure("DIM", foreground=COLORS["muted"])

    # ------------------------------------------------------------------
    # Logging & Tool Checks
    # ------------------------------------------------------------------

    def log(self, message: str, level: str = "INFO") -> None:
        """Thread-safe log appender."""
        def _append() -> None:
            ts = datetime.now().strftime("%H:%M:%S")
            self.log_text.configure(state="normal")
            self.log_text.insert("end", f"[{ts}] ", "DIM")
            self.log_text.insert("end", f"{message}\n", level)
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

        if threading.current_thread() is threading.main_thread():
            _append()
        else:
            self.after(0, _append)

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _check_tools_on_startup(self) -> None:
        has_texconv = self.texconv_path.is_file()
        has_ftex = self.ftextool_path.is_file()

        if has_texconv and has_ftex:
            self.tools_badge.configure(
                text="Tools Ready: texconv + FtexTool",
                fg="#3fb950",
                bg="#132a1c",
            )
            self.log(f"Tools verified in {self.tools_dir}", "SUCCESS")
        else:
            missing = []
            if not has_texconv:
                missing.append("texconv.exe")
            if not has_ftex:
                missing.append("FtexTool.exe")
            self.tools_badge.configure(
                text=f"Missing tools: {', '.join(missing)}",
                fg=COLORS["warn_fg"],
                bg=COLORS["warn_bg"],
            )
            self.log(
                f"Warning: Missing {', '.join(missing)} in {self.tools_dir}. "
                "Place texconv.exe and FtexTool.exe in ./tools/ before converting.",
                "WARN",
            )

        if HAS_DND:
            self.log("Drag-and-drop enabled (tkinterdnd2 detected).", "DIM")
        else:
            self.log("Tip: Install 'tkinterdnd2' (pip install tkinterdnd2) to enable PNG drag-and-drop.", "DIM")

    # ------------------------------------------------------------------
    # Step 1 & 2: Team Folder & Kit Slot Detection
    # ------------------------------------------------------------------

    def _browse_team_folder(self) -> None:
        initial = str(self.team_dir) if self.team_dir else str(self.script_dir)
        chosen = filedialog.askdirectory(
            title="Select Kitserver Team Folder (e.g. kit-server/Arsenal)",
            initialdir=initial,
        )
        if not chosen:
            return
        self.team_dir = Path(chosen)
        self.team_path_var.set(str(self.team_dir))
        self.refresh_btn.configure(state="normal")
        self.add_slot_btn.configure(state="normal")
        self._load_team_slots()

    def _refresh_team_folder(self) -> None:
        if self.team_dir and self.team_dir.is_dir():
            self._load_team_slots(preserve_selection=True)

    def _load_team_slots(self, preserve_selection: bool = False) -> None:
        assert self.team_dir is not None
        prev_name = self.selected_slot.name if (preserve_selection and self.selected_slot) else None

        self.slots = scan_team_folder(self.team_dir)
        self._populate_slot_tree(select_name=prev_name)

        if self.slots:
            summary = ", ".join(f"{s.name} [{s.label}]" for s in self.slots)
            self.log(f"Loaded team '{self.team_dir.name}' — detected {len(self.slots)} slot(s): {summary}", "INFO")
        else:
            self.log(
                f"Loaded team '{self.team_dir.name}' — no existing kit slots detected. "
                "Click '+ Add New Kit Slot' to create one.",
                "WARN",
            )
        self._update_apply_button_state()

    def _populate_slot_tree(self, select_name: Optional[str] = None) -> None:
        self.slot_tree.delete(*self.slot_tree.get_children())
        self.slot_map.clear()
        self.selected_slot = None

        target_iid: Optional[str] = None
        for slot in self.slots:
            iid = slot.name
            self.slot_map[iid] = slot
            self.slot_tree.insert(
                "",
                "end",
                iid=iid,
                values=(slot.name, slot.label, slot.status_text),
            )
            if select_name and slot.name.lower() == select_name.lower():
                target_iid = iid

        if target_iid is None and self.slots:
            target_iid = self.slots[0].name

        if target_iid:
            self.slot_tree.selection_set(target_iid)
            self.slot_tree.focus(target_iid)
            self.slot_tree.see(target_iid)
            self._on_slot_selected()
        else:
            self.slot_info_var.set("No kit slots selected.")

    def _on_slot_selected(self, _event: Optional[tk.Event] = None) -> None:
        sel = self.slot_tree.selection()
        if not sel:
            self.selected_slot = None
            self.slot_info_var.set("No kit slot selected.")
            self._update_apply_button_state()
            return

        slot = self.slot_map.get(sel[0])
        self.selected_slot = slot
        if slot and self.team_dir:
            order_file = "gk_order.ini" if slot.is_gk else "order.ini"
            slot_path = self.team_dir / slot.name
            action = "Create new folder, config.txt & update " + order_file if slot.is_new else (
                f"Backup & replace {slot.target_ftex_name}" if slot.has_ftex else f"Generate {slot.target_ftex_name}"
            )
            self.slot_info_var.set(
                f"Slot:   {slot.name} [{slot.label}]\n"
                f"Folder: {slot_path}\n"
                f"Target: {slot.target_ftex_name}  |  Action: {action}"
            )

            # Sync Player Name Placement controls with the slot's existing config.txt (if any)
            config_path = slot_path / "config.txt"
            if config_path.is_file():
                placement, name_y, back_y = read_name_placement_from_config(config_path)
                self.name_placement_var.set(placement)
                self.name_y_var.set(name_y)
                self.back_number_y_var.set(back_y)
                self._draw_placement_preview()
        self._update_apply_button_state()

    # ------------------------------------------------------------------
    # Player Name Placement (Top vs Bottom)
    # ------------------------------------------------------------------

    def _on_placement_preset_change(self) -> None:
        key = self.name_placement_var.get()
        preset = NAME_PLACEMENT_PRESETS.get(key, NAME_PLACEMENT_PRESETS["top"])
        self.name_y_var.set(preset["name_y"])
        self.back_number_y_var.set(preset["back_number_y"])
        self._draw_placement_preview()

    def _on_custom_coords_change(self) -> None:
        name_y, back_y = self._get_placement_values()
        self.name_placement_var.set("bottom" if name_y > back_y else "top")
        self._draw_placement_preview()

    def _get_placement_values(self) -> Tuple[int, int]:
        preset = NAME_PLACEMENT_PRESETS.get(self.name_placement_var.get(), NAME_PLACEMENT_PRESETS["top"])
        try:
            name_y = int(self.name_y_var.get())
        except (tk.TclError, ValueError):
            name_y = preset["name_y"]
        try:
            back_y = int(self.back_number_y_var.get())
        except (tk.TclError, ValueError):
            back_y = preset["back_number_y"]
        name_y = max(0, min(39, name_y))
        back_y = max(0, min(29, back_y))
        return name_y, back_y

    def _draw_placement_preview(self) -> None:
        c = self.placement_canvas
        c.delete("all")
        # Stylized jersey back silhouette
        c.create_polygon(
            22, 10, 32, 10, 36, 15, 48, 15, 52, 10, 62, 10,
            78, 22, 70, 36, 62, 32, 62, 74, 22, 74, 22, 32, 14, 36, 6, 22,
            fill="#2b3547",
            outline="#4c5d78",
            width=1.5,
        )
        is_bottom = self.name_placement_var.get() == "bottom"
        if is_bottom:
            # Number near top/mid, Player Name below number
            c.create_text(42, 37, text="10", fill="#e6edf3", font=("Segoe UI", 16, "bold"))
            c.create_text(42, 62, text="PLAYER", fill="#f0b429", font=("Segoe UI", 7, "bold"))
        else:
            # Player Name near top, Number below name
            c.create_text(42, 26, text="PLAYER", fill="#f0b429", font=("Segoe UI", 7, "bold"))
            c.create_text(42, 50, text="10", fill="#e6edf3", font=("Segoe UI", 16, "bold"))

    def _save_placement_only(self) -> None:
        if self.is_busy or not (self.team_dir and self.selected_slot):
            return
        slot = self.selected_slot
        slot_dir = self.team_dir / slot.name
        config_path = slot_dir / "config.txt"
        name_y, back_y = self._get_placement_values()
        placement_label = "Bottom (Below Number)" if name_y > back_y else "Top (Above Number)"

        try:
            slot_dir.mkdir(parents=True, exist_ok=True)
            if config_path.is_file():
                update_config_name_placement(config_path, name_y, back_y)
                self.log(
                    f"Updated {slot.name}/config.txt -> {placement_label} (NameY={name_y}, BackNumberY={back_y}).",
                    "SUCCESS",
                )
            else:
                config_path.write_text(
                    generate_default_config(slot.name, slot.is_gk, name_y=name_y, back_number_y=back_y),
                    encoding="utf-8",
                )
                self.log(
                    f"Generated {slot.name}/config.txt -> {placement_label} (NameY={name_y}, BackNumberY={back_y}).",
                    "SUCCESS",
                )
            messagebox.showinfo(
                "Placement Saved",
                f"Saved name placement for '{slot.name}':\n{placement_label}\nNameY={name_y}, BackNumberY={back_y}",
            )
            self._load_team_slots(preserve_selection=True)
        except Exception as exc:
            self.log(f"Failed to save config.txt placement: {exc}", "ERROR")
            messagebox.showerror("Save Failed", f"Could not update config.txt:\n{exc}")

    def _add_new_slot(self) -> None:
        if not self.team_dir:
            return
        dlg = AddSlotDialog(self, self.slots)
        self.wait_window(dlg)
        if not dlg.result:
            return

        name, is_gk = dlg.result
        new_slot = KitSlot(
            name=name,
            is_gk=is_gk,
            is_new=True,
            in_order_ini=False,
            has_folder=False,
            has_config=False,
            has_ftex=False,
            ftex_stem=name,
        )
        self.slots.append(new_slot)
        self._populate_slot_tree(select_name=name)
        order_file = "gk_order.ini" if is_gk else "order.ini"
        self.log(
            f"Queued new kit slot '{name}' [{new_slot.label}] (will generate config.txt & append to {order_file}).",
            "INFO",
        )

    # ------------------------------------------------------------------
    # Step 3: PNG Template Upload & Preview
    # ------------------------------------------------------------------

    def _browse_png(self) -> None:
        if self.is_busy:
            return
        initial = str(self.png_path.parent) if self.png_path else (
            str(self.team_dir) if self.team_dir else str(self.script_dir)
        )
        chosen = filedialog.askopenfilename(
            title="Select Kit PNG Template",
            initialdir=initial,
            filetypes=[("PNG Images", "*.png"), ("All Files", "*.*")],
        )
        if chosen:
            self._load_png(Path(chosen))

    def _on_file_drop(self, event: tk.Event) -> None:
        if self.is_busy:
            return
        paths = parse_dnd_paths(str(event.data))
        if not paths:
            return
        dropped = Path(paths[0])
        if dropped.suffix.lower() != ".png":
            messagebox.showwarning("Unsupported File", "Please drop a .png kit template image.")
            self.log(f"Ignored dropped file '{dropped.name}' (not a .png).", "WARN")
            return
        self._load_png(dropped)

    def _load_png(self, path: Path) -> None:
        if not path.is_file():
            self.log(f"PNG file not found: {path}", "ERROR")
            return
        try:
            with Image.open(path) as img:
                img.load()
                width, height = img.size
                mode = img.mode

                # Render thumbnail over checkerboard for transparent PNGs
                thumb = img.convert("RGBA")
                thumb.thumbnail((PREVIEW_BOX_SIZE, PREVIEW_BOX_SIZE), Image.Resampling.LANCZOS)
                bg = create_checkerboard(max(thumb.width, thumb.height))
                bg = bg.crop((0, 0, thumb.width, thumb.height)).convert("RGBA")
                composed = Image.alpha_composite(bg, thumb).convert("RGB")
                photo = ImageTk.PhotoImage(composed)
        except Exception as exc:
            messagebox.showerror("Image Load Error", f"Could not open PNG:\n{exc}")
            self.log(f"Failed to load PNG '{path.name}': {exc}", "ERROR")
            return

        self.png_path = path
        self.png_size = (width, height)
        self.preview_photo = photo

        self.preview_label.configure(image=photo, text="")
        self.clear_png_btn.configure(state="normal")

        size_kb = path.stat().st_size / 1024.0
        self.png_meta_var.set(
            f"{path.name}  |  {width}×{height} px  |  {mode}  |  {size_kb:.1f} KB"
        )

        # Resolution check (2048x2048)
        if (width, height) != RECOMMENDED_SIZE:
            warn_msg = (
                f"⚠ Resolution Warning: Image is {width}×{height} px. "
                f"SP Football Life / PES 2021 kits should be 2048×2048 px."
            )
            self.warn_label.configure(text=warn_msg)
            self.warn_label.pack(fill="x", pady=(2, 4), before=self.apply_btn)
            self.log(f"Loaded '{path.name}' ({width}×{height}) — WARNING: not 2048×2048!", "WARN")
        else:
            self.warn_label.pack_forget()
            self.log(f"Loaded '{path.name}' ({width}×{height}, {mode}).", "INFO")

        self._update_apply_button_state()

    def _clear_png(self) -> None:
        self.png_path = None
        self.png_size = None
        self.preview_photo = None
        drop_hint = (
            "Drag & drop a .PNG kit here\nor click to browse"
            if HAS_DND
            else "Click here to browse for a .PNG kit\n(Install 'tkinterdnd2' to enable drag & drop)"
        )
        self.preview_label.configure(image="", text=drop_hint)
        self.png_meta_var.set("No PNG loaded.")
        self.warn_label.pack_forget()
        self.clear_png_btn.configure(state="disabled")
        self._update_apply_button_state()

    def _update_apply_button_state(self) -> None:
        has_slot = not self.is_busy and self.team_dir is not None and self.selected_slot is not None
        ready = has_slot and self.png_path is not None
        self.apply_btn.configure(state="normal" if ready else "disabled")
        self.save_placement_btn.configure(state="normal" if has_slot else "disabled")

    # ------------------------------------------------------------------
    # Step 4: Auto-Convert & Replace / Generate Files
    # ------------------------------------------------------------------

    def _apply_kit(self) -> None:
        if not (self.team_dir and self.selected_slot and self.png_path):
            return

        # Verify external tools exist before launching worker thread
        missing = [p.name for p in (self.texconv_path, self.ftextool_path) if not p.is_file()]
        if missing:
            messagebox.showerror(
                "Missing Conversion Tools",
                f"Could not find {', '.join(missing)} in:\n{self.tools_dir}\n\n"
                "Please place texconv.exe and FtexTool.exe in the ./tools/ folder next to this script.",
            )
            self.log(f"Aborted: missing {', '.join(missing)} in {self.tools_dir}.", "ERROR")
            return

        # Confirm if resolution is not 2048x2048
        if self.png_size and self.png_size != RECOMMENDED_SIZE:
            proceed = messagebox.askyesno(
                "Non-Standard Resolution",
                f"The selected PNG is {self.png_size[0]}×{self.png_size[1]} px instead of 2048×2048 px.\n\n"
                "Continue converting anyway?",
            )
            if not proceed:
                self.log("Conversion cancelled by user due to non-2048×2048 resolution.", "WARN")
                return

        self._set_busy(True)
        team_dir = self.team_dir
        slot = self.selected_slot
        png_path = self.png_path
        name_y, back_y = self._get_placement_values()

        worker = threading.Thread(
            target=self._run_conversion_pipeline,
            args=(team_dir, slot, png_path, name_y, back_y),
            daemon=True,
        )
        worker.start()

    def _set_busy(self, busy: bool) -> None:
        self.is_busy = busy
        state = "disabled" if busy else "normal"
        self.browse_team_btn.configure(state=state)
        self.refresh_btn.configure(state=state if self.team_dir else "disabled")
        self.add_slot_btn.configure(state=state if self.team_dir else "disabled")
        self.browse_png_btn.configure(state=state)
        self.clear_png_btn.configure(state=state if self.png_path else "disabled")
        self.name_y_spin.configure(state=state)
        self.back_y_spin.configure(state=state)
        self.apply_btn.configure(
            text="Converting PNG → DDS → FTEX..." if busy else "Apply / Generate Kit"
        )
        self._update_apply_button_state()

    def _run_subprocess(self, cmd: List[str], cwd: Path) -> subprocess.CompletedProcess:
        kwargs = {
            "cwd": str(cwd),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        return subprocess.run(cmd, **kwargs)

    def _run_conversion_pipeline(
        self,
        team_dir: Path,
        slot: KitSlot,
        png_path: Path,
        name_y: int,
        back_y: int,
    ) -> None:
        slot_dir = team_dir / slot.name
        target_ftex = slot_dir / slot.target_ftex_name
        placement_label = "Bottom (Below Number)" if name_y > back_y else "Top (Above Number)"
        self.log(f"--- Starting kit apply for '{slot.name}' [{slot.label}] ---", "INFO")

        try:
            # 1. Ensure slot directory exists
            if not slot_dir.is_dir():
                slot_dir.mkdir(parents=True, exist_ok=True)
                self.log(f"Created slot folder: {slot_dir}", "INFO")

            # 2. Backup existing .ftex if present (never overwrite a good .bak with a tiny header-only file)
            if target_ftex.is_file():
                backup_path = target_ftex.with_name(f"{target_ftex.name}.bak")
                if target_ftex.stat().st_size >= 4096 or not backup_path.is_file():
                    shutil.copy2(target_ftex, backup_path)
                    self.log(f"Backup created: {backup_path.name}", "SUCCESS")
                else:
                    self.log(
                        f"Kept existing {backup_path.name} (current {target_ftex.name} is < 4 KB).",
                        "DIM",
                    )

            # 3. Convert PNG -> DDS -> FTEX inside an isolated temp directory
            with tempfile.TemporaryDirectory(prefix="kitserver_conv_") as tmp:
                tmp_dir = Path(tmp)
                work_png = tmp_dir / f"{slot.ftex_stem or slot.name}.png"
                shutil.copy2(png_path, work_png)

                # Step 3a: texconv.exe -f BC3_UNORM -y
                self.log("Running texconv.exe (-f BC3_UNORM -y)...", "INFO")
                tex_cmd = [
                    str(self.texconv_path),
                    "-f",
                    "BC3_UNORM",
                    "-y",
                    "-o",
                    str(tmp_dir),
                    str(work_png),
                ]
                tex_res = self._run_subprocess(tex_cmd, cwd=tmp_dir)
                if tex_res.returncode != 0:
                    detail = (tex_res.stderr or tex_res.stdout or "Unknown error").strip()
                    raise RuntimeError(f"texconv.exe failed (code {tex_res.returncode}): {detail}")

                dds_path = work_png.with_suffix(".dds")
                if not dds_path.is_file():
                    dds_candidates = list(tmp_dir.glob("*.dds"))
                    if not dds_candidates:
                        raise RuntimeError("texconv.exe succeeded but no .dds file was produced.")
                    dds_path = dds_candidates[0]
                self.log(f"DDS created: {dds_path.name}", "INFO")

                # Step 3b: FtexTool.exe -f 0 (embed all mipmaps into a single self-contained PES 2021 .ftex)
                self.log("Running FtexTool.exe -f 0 (embedded PES 2021 FTEX)...", "INFO")
                ftex_cmd = [str(self.ftextool_path), "-f", "0", str(dds_path)]
                ftex_res = self._run_subprocess(ftex_cmd, cwd=tmp_dir)
                if ftex_res.returncode != 0:
                    detail = (ftex_res.stderr or ftex_res.stdout or "Unknown error").strip()
                    raise RuntimeError(f"FtexTool.exe failed (code {ftex_res.returncode}): {detail}")

                out_ftex = dds_path.with_suffix(".ftex")
                if not out_ftex.is_file():
                    ftex_candidates = list(tmp_dir.glob("*.ftex"))
                    if not ftex_candidates:
                        raise RuntimeError("FtexTool.exe succeeded but no .ftex file was produced.")
                    out_ftex = ftex_candidates[0]

                ftex_bytes = out_ftex.stat().st_size
                if ftex_bytes < 4096:
                    raise RuntimeError(
                        f"Generated .ftex is only {ftex_bytes} bytes (header-only, missing embedded pixel data). "
                        "Make sure you are using FtexTool v0.4.0+ that supports '-f 0'."
                    )

                # Copy final .ftex into the slot folder
                shutil.copy2(out_ftex, target_ftex)
                self.log(
                    f"Saved FTEX: {target_ftex} ({ftex_bytes / 1024:.1f} KB embedded)",
                    "SUCCESS",
                )

            # 4. Generate default config.txt for new slots, or update placement in existing config.txt
            config_path = slot_dir / "config.txt"
            if slot.is_new or not config_path.is_file():
                config_content = generate_default_config(
                    slot.name,
                    slot.is_gk,
                    name_y=name_y,
                    back_number_y=back_y,
                )
                config_path.write_text(config_content, encoding="utf-8")
                self.log(
                    f"Generated config.txt in {slot.name}/ — {placement_label} (NameY={name_y}, BackNumberY={back_y})",
                    "SUCCESS",
                )
            else:
                update_config_name_placement(config_path, name_y, back_y)
                self.log(
                    f"Updated {slot.name}/config.txt — {placement_label} (NameY={name_y}, BackNumberY={back_y})",
                    "SUCCESS",
                )

            # 5. Update order.ini/order.txt or gk_order.ini/gk_order.txt if new or not yet listed
            if slot.is_new or not slot.in_order_ini:
                ini_path = resolve_order_file(team_dir, is_gk=slot.is_gk)
                ini_name = ini_path.name
                if append_to_order_ini(ini_path, slot.name):
                    self.log(f"Appended '{slot.name}' to {ini_name}", "SUCCESS")
                else:
                    self.log(f"'{slot.name}' already listed in {ini_name}", "DIM")

            self.log(f"Completed! Kit '{slot.name}' is ready in {team_dir.name}.", "SUCCESS")
            self.after(0, lambda: self._on_conversion_done(slot.name, error=None))

        except Exception as exc:
            self.log(f"Conversion failed: {exc}", "ERROR")
            self.after(0, lambda err=str(exc): self._on_conversion_done(slot.name, error=err))

    def _on_conversion_done(self, slot_name: str, error: Optional[str]) -> None:
        self._set_busy(False)
        if error:
            messagebox.showerror("Conversion Failed", error)
            return
        if self.team_dir and self.team_dir.is_dir():
            self.slots = scan_team_folder(self.team_dir)
            self._populate_slot_tree(select_name=slot_name)
        messagebox.showinfo("Kit Applied", f"Kit '{slot_name}' has been converted and installed successfully!")


def main() -> None:
    app = KitserverManagerApp()
    app.mainloop()


if __name__ == "__main__":
    main()
