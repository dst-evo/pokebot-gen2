"""
Tabs next to the game screen in debug mode (`--debug`).

The Gen 3 bot's tabs (tasks, battle, player, map, event flags and vars, ...) read Gen 3 memory
structures and have been removed; only the Emulator tab, which doesn't depend on the game, is left.
"""

import contextlib
import tkinter
from datetime import datetime
from enum import Enum
from tkinter import ttk
from typing import TYPE_CHECKING, Optional

from modules.context import context
from modules.gui.emulator_controls import DebugTab
from modules.gui.scaling import scaled

if TYPE_CHECKING:
    from modules.libmgba import LibmgbaEmulator


def _copy_to_clipboard(text: str) -> None:
    context.gui.window.clipboard_clear()
    context.gui.window.clipboard_append(text)


class FancyTreeview:
    def __init__(
        self,
        root: ttk.Widget,
        height=22,
        row=0,
        column=0,
        column_span=1,
        additional_context_actions: Optional[dict[str, callable]] = None,
        on_highlight: Optional[callable] = None,
        on_double_click: Optional[callable] = None,
    ):
        if additional_context_actions is None:
            additional_context_actions = {}

        treeview_scrollbar_combo = ttk.Frame(root)
        treeview_scrollbar_combo.columnconfigure(0, weight=1)
        treeview_scrollbar_combo.rowconfigure(0, weight=1)
        treeview_scrollbar_combo.grid(row=row, column=column, columnspan=column_span, sticky="NSWE")

        self._items = {}
        self._tv = ttk.Treeview(
            treeview_scrollbar_combo, columns="value", show="tree headings", selectmode="browse", height=height
        )

        self._tv.column("#0", width=scaled(220))
        self._tv.heading("#0", text="Key", anchor="w")
        self._tv.column("value", width=scaled(270))
        self._tv.heading("value", text="Value", anchor="w")

        scrollbar = ttk.Scrollbar(treeview_scrollbar_combo, orient=tkinter.VERTICAL, command=self._tv.yview)
        scrollbar.grid(row=0, column=1, sticky="NSWE")
        self._tv.configure(yscrollcommand=scrollbar.set)
        self._tv.grid(row=0, column=0, sticky="NSWE")

        self._context_menu = tkinter.Menu(self._tv, tearoff=0)
        self._context_menu.add_command(label="Copy Value", command=self._handle_copy)
        for action in additional_context_actions:
            self._context_menu.add_command(
                label=action, command=lambda a=action: self._handle_action(additional_context_actions[a])
            )

        self._tv.bind("<Button-3>", self._handle_right_click)
        self._tv.bind("<Up>", lambda _: root.focus_set())
        self._tv.bind("<Down>", lambda _: root.focus_set())
        self._tv.bind("<Left>", lambda _: root.focus_set())
        self._tv.bind("<Right>", lambda _: root.focus_set())

        if on_highlight is not None:
            self._tv.bind("<ButtonRelease-1>", lambda _: on_highlight(self._tv.item(self._tv.focus())["text"]))

        if on_double_click is not None:
            self._tv.bind("<Double-Button-1>", lambda _: on_double_click(self._tv.item(self._tv.focus())["text"]))

    def update_data(self, data: dict) -> None:
        found_items = self._update_dict(data, "", "")
        missing_items = set(self._items.keys()) - set(found_items)
        for key in missing_items:
            with contextlib.suppress(tkinter.TclError):
                self._tv.delete(self._items[key])
            del self._items[key]

    def _update_dict(self, data: any, key_prefix: str, parent: str) -> list[str]:
        found_items = []

        for key in data:
            item_key = f"{key_prefix}{key}"
            # BattleStateSide._battle_state is a circular reference.
            if key == "__value" or key == "_battle_state":
                pass
            elif type(data[key]) is dict:
                if item_key in self._items:
                    item = self._items[item_key]
                    self._tv.item(item, values=(data[key].get("__value", ""),))
                else:
                    item = self._tv.insert(parent, tkinter.END, text=key, values=(data[key].get("__value", ""),))
                    self._items[item_key] = item
                found_items.append(item_key)
                found_items.extend(self._update_dict(data[key], f"{key_prefix}{key}.", item))
            elif isinstance(data[key], (list, set, tuple, frozenset)):
                value = ""
                if isinstance(data[key], tuple):
                    value = str(data[key])

                if item_key in self._items:
                    item = self._items[item_key]
                    self._tv.item(item, values=(value,))
                else:
                    item = self._tv.insert(parent, tkinter.END, text=key, values=(value,))
                    self._items[item_key] = item
                found_items.append(item_key)

                d = {str(i): data[key][i] for i in range(len(data[key]))}
                found_items.extend(self._update_dict(d, f"{key_prefix}{key}.", item))
            elif isinstance(data[key], (bool, int, float, complex, str, bytes, bytearray)):
                if item_key in self._items:
                    item = self._items[item_key]
                    self._tv.item(item, values=(data[key],))
                else:
                    item = self._tv.insert(parent, tkinter.END, text=key, values=(data[key],))
                    self._items[item_key] = item
                found_items.append(item_key)
            elif isinstance(data[key], Enum):
                if item_key in self._items:
                    item = self._items[item_key]
                    self._tv.item(item, values=(data[key].name,))
                else:
                    item = self._tv.insert(parent, tkinter.END, text=key, values=(data[key].name,))
                    self._items[item_key] = item
                found_items.append(item_key)
            else:
                if data[key].__str__ is not object.__str__:
                    value = str(data[key])
                else:
                    value = f"object({data[key].__class__.__name__})"

                if item_key in self._items:
                    item = self._items[item_key]
                    self._tv.item(item, values=(value,))
                else:
                    item = self._tv.insert(parent, tkinter.END, text=key, values=(value,))
                    self._items[item_key] = item
                found_items.append(item_key)

                if hasattr(data[key], "debug_dict_value") and callable(data[key].debug_dict_value):
                    properties = data[key].debug_dict_value()
                else:
                    properties = {}
                    with contextlib.suppress(AttributeError):
                        for k in data[key].__dict__:
                            properties[k] = data[key].__dict__[k]
                    for k in dir(data[key].__class__):
                        if isinstance(getattr(data[key].__class__, k), property):
                            properties[k] = getattr(data[key], k)

                found_items.extend(self._update_dict(properties, f"{key_prefix}{key}.", item))

        return found_items

    def _handle_right_click(self, event) -> None:
        if item := self._tv.identify_row(event.y):
            self._tv.selection_set(item)
            self._context_menu.tk_popup(event.x_root, event.y_root)

    def _handle_copy(self) -> None:
        selection = self._tv.selection()
        if len(selection) < 1:
            return

        _copy_to_clipboard(str(self._tv.item(selection[0])["values"][0]))

    def _handle_action(self, callback: callable) -> None:
        selection = self._tv.selection()
        if len(selection) < 1:
            return

        callback(self._tv.item(selection[0])["text"])


class EmulatorTab(DebugTab):
    _tv: FancyTreeview

    def draw(self, root: ttk.Notebook):
        frame = ttk.Frame(root, padding=10)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self._tv = FancyTreeview(frame)
        root.add(frame, text="Emulator")

    def update(self, emulator: "LibmgbaEmulator"):
        self._tv.update_data(self._get_data())

    def _get_data(self):
        from modules.libmgba import input_map

        current_inputs = context.emulator.get_inputs()
        inputs_dict = {"__value": []}
        for input in input_map:
            if input_map[input] & context.emulator._held_inputs:
                inputs_dict[input] = "Held"
            elif input_map[input] & current_inputs:
                inputs_dict[input] = "Pressed"
            else:
                inputs_dict[input] = "-"
            if inputs_dict[input] != "-":
                inputs_dict["__value"].append(input)
        if len(inputs_dict["__value"]) > 0:
            inputs_dict["__value"] = ", ".join(inputs_dict["__value"])
        else:
            inputs_dict["__value"] = "-"

        session_total_seconds = context.frame / 59.727500569606
        session_hours = int(session_total_seconds / 3600)
        session_minutes = int((session_total_seconds % 3600) / 60)
        session_seconds = int(session_total_seconds % 60)
        session_time_at_1x = f"{session_hours:,}:{session_minutes:02}:{session_seconds:02}"

        rtc_core = context.emulator._core.rtc._core.rtc
        match rtc_core.override:
            case 0:
                rtc = datetime.now()
            case 1:
                rtc = datetime.fromtimestamp(rtc_core.value / 1000)
            case 2:
                rtc = datetime.fromtimestamp(rtc_core.value / 1000)
            case 3:
                rtc = datetime.fromtimestamp(datetime.now().timestamp() + rtc_core.value / 1000)
            case _:
                rtc = None

        return {
            "Inputs": inputs_dict,
            "Emulator Frame": f"{context.emulator.get_frame_count():,}",
            "Session Frame": f"{context.frame:,}",
            "Session Time at 1×": f"{session_time_at_1x}",
            "Encounters/h (at 1×)": context.stats.encounter_rate_at_1x,
            "Encounters in Timing Log": len(context.stats._encounter_timestamps),
            "Controller Stack": [controller.__qualname__ for controller in context.controller_stack],
            "RTC": rtc.isoformat() if rtc is not None else None,
            "Currently Running Actions": context.debug_action_stack,
            "Debug Values": context.debug_values,
        }
