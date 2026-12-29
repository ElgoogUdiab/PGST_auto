"""Read-only PGST 1.0.2 (Steam) UE 5.8 adapter. No arbitrary process or address API."""
import ctypes as ct
import struct
from datetime import datetime, timezone
from pathlib import Path
import win32api
import win32process

rpm = ct.WinDLL("kernel32", use_last_error=True).ReadProcessMemory
rpm.argtypes = (ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_size_t, ct.c_void_p)
rpm.restype = ct.c_int


class Unavailable(RuntimeError):
    pass


class Live:
    def __init__(self, hwnd, exe):
        if not hwnd:
            raise Unavailable("No PGST window")
        self.widget_address = 0
        self.pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        self.proc = win32api.OpenProcess(0x410, False, self.pid)
        try:
            self.base = win32process.EnumProcessModules(self.proc)[0]
            if Path(win32process.GetModuleFileNameEx(self.proc, self.base)) != exe:
                raise Unavailable("Wrong game executable")
            pe = self.base + self.i(self.base+60)
            if self.read(pe, 8) != b"PE\0\0\x64\x86\x08\0" or self.read(pe+8, 4) != bytes.fromhex("ff9cd98e"):
                raise Unavailable("Unsupported PGST build. Verify offsets before use.")
            self.pool = struct.unpack("<128Q", self.read(self.base+0x884DB10, 1024))
            self.world = self.q(self.base+0x899E630)
            if self.name(0) != "None" or self.cls(self.world) != "World":
                raise Unavailable("World not ready")
            self.gi = self.q(self.world+0x228)
            self.pr = self.subsystem(self.gi+0x108, "BCS_PlayerProgressSubsystem")
            if not self.pr:
                raise Unavailable("Player progress not ready")
        except Exception:
            self.proc.Close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.proc.Close()

    def read(self, addr, n):
        if not n:
            return b""
        if not (65536 <= addr < 2**47 and 0 < n <= 65536):
            raise Unavailable("Invalid PGST data layout")
        buf = ct.create_string_buffer(n)
        if not rpm(int(self.proc), addr, buf, n, None):
            raise Unavailable("Game object changed during read. Retry after loading.")
        return buf.raw

    def q(self, addr):
        return int.from_bytes(self.read(addr, 8), "little")

    def i(self, addr):
        return int.from_bytes(self.read(addr, 4), "little", signed=True)

    def flag(self, addr):
        return bool(self.read(addr, 1)[0])

    def name(self, idx):
        if not 0 <= idx < len(self.pool)*65536:
            raise Unavailable("Invalid PGST name")
        addr = self.pool[idx >> 16] + (idx & 65535)*2
        hdr = int.from_bytes(self.read(addr, 2), "little")
        wide = hdr & 1
        return self.read(addr+2, (hdr >> 6)*(1+wide)).decode("utf-16le" if wide else "utf8")

    def obj(self, x):
        return self.name(self.i(x+24)) if x else None

    def cls(self, x):
        return self.obj(self.q(x+16)) if x else None

    def rows(self, addr, fmt, sparse=False):
        header = self.read(addr, 16)
        ptr, n, cap = struct.unpack("<Qii", header)
        if not 0 <= n <= cap <= 4096 or sparse and n > 128:
            raise Unavailable("Unsupported game collection size")
        mask = (1 << n)-1
        if sparse:
            if self.i(addr+40) != n or self.i(addr+44) != 128:
                raise Unavailable("Unsupported PGST map layout")
            mask = int.from_bytes(self.read(addr+16, 16), "little")
        data = self.read(ptr, n * struct.calcsize(fmt))
        if self.read(addr, 16) != header:
            raise Unavailable("Collection changed, retry")
        return [v for i, v in enumerate(struct.iter_unpack(fmt, data)) if mask >> i & 1]

    def pointers(self, addr):
        return [v for v, in self.rows(addr, "<Q")]

    def subsystem(self, addr, target):
        for key, value in self.rows(addr, "<QQ8x", True):
            if self.obj(key) == target and self.cls(value) == target:
                return value
        return None

    def common(self):
        if self.q(self.base+0x899E630) != self.world:
            raise Unavailable("Map changed, retry")
        return dict(live=True, source="PGST runtime", map=self.obj(self.world),
                    sampled_utc=datetime.now(timezone.utc).isoformat(),
                    run_round=self.i(self.pr+0x26c), game_level=self.i(self.pr+0x19c),
                    level_wins=self.i(self.pr+0x274),
                    coins=self.i(self.pr+0x238), player_level=self.i(self.pr+0x24c),
                    xp=self.i(self.pr+0x250), alcohol_max=self.i(self.pr+0x23c),
                    lp=self.i(self.pr+0x244), max_lp=self.i(self.pr+0x248))

    def card(self, x, trick=False):
        if not x:
            return None
        types = ("BCS_SkillItemDataAsset", "BCS_FamSkillItemDataAsset") if trick else ("BCS_DrinkDataAsset",)
        if self.cls(x) not in types:
            raise Unavailable("Unexpected card type")
        out = dict(id=self.i(x+0x34), asset=self.obj(x), enabled=self.flag(x+0x30))
        if trick:
            out.update(required_alcohol=self.i(x+0x84), percentage=self.flag(x+0x88),
                       selectable=self.flag(x+0xa1), sealed=self.flag(x+0x130),
                       face_down=self.flag(x+0x131), special=self.flag(x+0x31))
        else:
            out.update(alcohol=self.i(x+0x4c), final_alcohol=self.i(x+0x50),
                       result_alcohol=self.i(x+0x58), blessings=self.i(x+0xac),
                       tp=self.i(x+0x5c), special=self.flag(x+0x48))
        return out

    def inventory(self):
        p = self.pr
        def ids(offset):
            return [self.i(x+52) for x in self.pointers(p+offset) if x]
        ranks = dict(self.rows(p+0x338, "<ii8x", True))
        def catalog(offset, unlocked, trick):
            result = []
            for key, x in self.rows(p+offset, "<i4xQ8x", True):
                card = self.card(x, trick)
                if not card or card["id"] != key:
                    raise Unavailable("Card cache changed")
                card["unlocked"] = key in unlocked
                if trick:
                    card["rank"] = ranks.get(key, 0)
                    card["random_draw_rate"] = self.i(x+0x7c)
                    card["hand_count_draw_decay"] = struct.unpack("<f",self.read(x+0x80,4))[0]
                    card["requires_unopened_glass"] = self.flag(x+0xa2)
                else:
                    card["draw_only_by_transform"] = self.flag(x+0x49)
                result.append(card)
            if not result or not set(unlocked).issubset(c["id"] for c in result):
                raise Unavailable("Card catalog not ready")
            return sorted(result, key=lambda c: c["id"])
        return dict(drinks=catalog(0x420, ids(0x2e0), False),
                    tricks=catalog(0x470, ids(0x2f0), True),
                    equipped_trick_ids=ids(0x300), retired_trick_ids=ids(0x310),
                    **self.common())

    def drinker(self, actor):
        status = self.q(actor+0x340) if actor else 0
        if not status:
            return None
        return dict(alcohol=self.i(status+0x124), previous=self.i(status+0x128),
                    limit=self.i(status+0x12c), busted=self.flag(status+0x120),
                    tp=self.i(status+0x198), level=self.i(status+0x188),
                    total_consumed=self.i(status+0x19c))

    def selection(self, focus, *, on_board=False):
        if not focus:
            return None
        cl = self.q(focus+16)
        for _ in range(12):
            if not cl:
                break
            kind = self.obj(cl)
            if kind == "BCS_Drink" and on_board:
                return dict(kind=kind)
            if kind in ("BCS_Drink", "BCS_SkillItem"):
                return dict(kind=kind, card=self.card(self.q(focus+0x2b0), kind=="BCS_SkillItem"))
            if kind == "BCS_Glass":
                return dict(kind=kind)
            cl = self.q(cl+64)
        return dict(kind=self.cls(focus))

    def glass_state(self, g, slot, focus):
        # bIsKnownToPlayer can be set before the player has revealed a cup.
        # Never follow the DrinkData pointer or sample the multiplier while closed.
        view = dict(slot=slot, focused=g == focus or self.flag(g+0x2ec),
                    opened=False, known=False, drink=None, multiplier=None,
                    modified_alcohol=None)
        if not self.flag(g+0x2ed):
            return view
        drink = self.card(self.q(g+0x2e0))
        multiplier = struct.unpack("<f", self.read(g+0x2e8,4))[0]
        if drink and self.flag(g+0x2ed):
            view.update(opened=True, known=True, drink=drink, multiplier=multiplier,
                        modified_alcohol=drink["alcohol"]*multiplier)
        return view

    def ui(self, controller):
        if self.cls(controller) != "BP_PlayerController_MainGame_C":
            return None
        nav = self.q(controller+0x7f0)
        if not nav:
            return None
        widget = self.q(nav+0xc8) or self.q(nav+0xc0)
        if not widget:
            return None
        self.widget_address = widget
        current = self.q(widget+0x358)
        return dict(widget=self.obj(widget), focus=self.obj(current),
                    component_class=self.cls(current))

    def proposed_rules(self, expected):
        # LastSuggested* persists after confirmation. Only called by the proposal UI.
        m=self.subsystem(self.world+0x9f0,"BCS_MainGameSubsystem")
        ids=[]
        if m:
            for off in (0x680,0x688)[:expected]:
                x=self.q(m+off)
                if not x or self.cls(x)!="BCS_FamSkillItemDataAsset":
                    break
                ids.append(self.i(x+0x34))
        return ids

    def battle(self):
        m = self.subsystem(self.world+0x9f0, "BCS_MainGameSubsystem")
        if not m:
            return dict(active=False, mode="outside_match", **self.common())
        local = self.pointers(self.gi+0x38)
        controller = self.q(local[0]+0x30) if local and local[0] else 0
        pawn = self.obj(self.q(controller+0x2e8)) if controller else None
        search = self.subsystem(self.world+0x9f0, "BCS_SearchModeSubsystem")
        if pawn == "BP_Player_Search_C" and search:
            return dict(active=False, mode="exploration", pawn=pawn,
                        remaining=self.i(search+0x78), maximum=self.i(search+0x74),
                        event_scene=self.flag(search+0xc8), **self.common())
        sel = self.subsystem(self.world+0x9f0, "BCS_ActorSelectionSubsystem")
        focus = self.q(sel+0xb8) if sel else 0
        phase, turn = self.i(m+0xc0), self.i(m+0x37c)
        player, fam = self.q(m+0xb0), self.q(m+0xb8)
        handler = self.q(m+0x1e8)
        glasses = []
        for slot, g in enumerate(self.pointers(handler+0x310) if handler else [], 1):
            if not g:
                continue
            glasses.append(self.glass_state(g,slot,focus))
        def cards(addr, trick=False):
            return [self.card(x, trick) for x in self.pointers(addr)]
        ready = bool(player and fam and pawn and self.q(m+0xa8))
        ui = self.ui(controller)
        state = dict(active=ready, mode="battle" if ready else "transition", pawn=pawn, ui=ui,
                     phase=phase, turn=turn,
                     event_scene=self.flag(m+0x458), player=self.drinker(player),
                     bartender=self.drinker(fam), glasses=glasses, focus=self.obj(focus),
                     selection=self.selection(focus,on_board=bool(glasses)), bartender_tricks=cards(m+0x2b8, True),
                     hand=cards(m+0x1f0), played=cards(m+0x200),
                     tricks=cards(self.pr+0x300, True), deck_count=self.i(m+0xd0),
                     fam_rule_gauge=self.i(m+0x630), reverse_selection=self.flag(m+0x2c9))
        if ui and ui["widget"] == "WB_Choise_C" and not glasses:
            # Preserve multiplicity, not the internal deck order.
            state["offered_drinks"] = sorted(cards(m+0xc8),key=lambda d:(d["id"],d["alcohol"]))
            state["choice"] = {"NavButtonLeft":"change", "NavButtonRight":"accept"}.get(ui["focus"])
        if (phase,turn) != (self.i(m+0xc0), self.i(m+0x37c)):
            raise Unavailable("Phase changed, retry")
        return dict(**state, **self.common())
