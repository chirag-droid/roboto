import tkinter as tk
from tkinter import ttk, messagebox
import threading
import time

# Library Imports
from scservo_sdk.port_handler import PortHandler
from scservo_sdk.sms_sts import sms_sts
from scservo_sdk.scscl import scscl
from scservo_sdk.scservo_def import *


# -------------------------
# Scrollable container (Canvas + Scrollbars)
# -------------------------
class ScrollableFrame(ttk.Frame):
    """
    A scrollable frame that can contain any widgets.
    Supports:
      - Vertical + Horizontal scrollbars
      - Mouse wheel scrolling
      - Trackpad scrolling (Windows/Linux typical)
    """
    def __init__(self, parent, *args, **kwargs):
        super().__init__(parent, *args, **kwargs)

        self.canvas = tk.Canvas(self, highlightthickness=0)
        self.v_scroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.h_scroll = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)

        self.canvas.configure(yscrollcommand=self.v_scroll.set, xscrollcommand=self.h_scroll.set)

        self.v_scroll.grid(row=0, column=1, sticky="ns")
        self.h_scroll.grid(row=1, column=0, sticky="ew")
        self.canvas.grid(row=0, column=0, sticky="nsew")

        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        # Inner frame inside the canvas
        self.inner = ttk.Frame(self.canvas)
        self.window_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        # Resize scroll region whenever inner frame size changes
        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        # Mouse wheel bindings (bind on entering canvas)
        self.canvas.bind("<Enter>", self._bind_mousewheel)
        self.canvas.bind("<Leave>", self._unbind_mousewheel)

    def _on_inner_configure(self, event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        # Keep inner frame width at least canvas width (prevents weird clipping)
        # Horizontal scroll will still work if content is wider than canvas.
        canvas_w = event.width
        self.canvas.itemconfigure(self.window_id, width=canvas_w)

    def _bind_mousewheel(self, event=None):
        # Windows / Linux
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel, add="+")
        self.canvas.bind_all("<Shift-MouseWheel>", self._on_shift_mousewheel, add="+")
        # Linux (some systems)
        self.canvas.bind_all("<Button-4>", self._on_linux_wheel_up, add="+")
        self.canvas.bind_all("<Button-5>", self._on_linux_wheel_down, add="+")
        self.canvas.bind_all("<Shift-Button-4>", self._on_linux_shift_up, add="+")
        self.canvas.bind_all("<Shift-Button-5>", self._on_linux_shift_down, add="+")

    def _unbind_mousewheel(self, event=None):
        try:
            self.canvas.unbind_all("<MouseWheel>")
            self.canvas.unbind_all("<Shift-MouseWheel>")
            self.canvas.unbind_all("<Button-4>")
            self.canvas.unbind_all("<Button-5>")
            self.canvas.unbind_all("<Shift-Button-4>")
            self.canvas.unbind_all("<Shift-Button-5>")
        except Exception:
            pass

    def _on_mousewheel(self, event):
        # Windows: event.delta is +/-120
        # On some systems can be different; normalize a bit
        delta = -1 * int(event.delta / 120) if event.delta else 0
        self.canvas.yview_scroll(delta, "units")

    def _on_shift_mousewheel(self, event):
        delta = -1 * int(event.delta / 120) if event.delta else 0
        self.canvas.xview_scroll(delta, "units")

    def _on_linux_wheel_up(self, event):
        self.canvas.yview_scroll(-1, "units")

    def _on_linux_wheel_down(self, event):
        self.canvas.yview_scroll(1, "units")

    def _on_linux_shift_up(self, event):
        self.canvas.xview_scroll(-1, "units")

    def _on_linux_shift_down(self, event):
        self.canvas.xview_scroll(1, "units")


class AdvancedSCServoGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("SCServo SDK - Professional Suite (Scrollable)")
        self.root.geometry("1200x980")

        self.portHandler = None
        self.servo = None
        self.connected = False
        self.is_monitoring = False

        # ✅ GLOBAL MOTOR IDS (7 motors)
        self.MOTOR_IDS = [1, 2, 3, 5, 11, 15, 17]

        # ✅ HOME POSITION (0..4095)
        self.HOME_POS = 2048

        # ✅ Wrap range (0..4095) for modulo wrap
        self.WRAP_RANGE = 4096

        # ✅ Per-servo selection (checkbox)
        self.sel_vars = {}  # sid -> tk.BooleanVar

        # ✅ Revolution counter per motor (increases when wrap occurs)
        self.rev_count = {sid: 0 for sid in self.MOTOR_IDS}

        self.setup_ui()

    # -------------------------
    # UI
    # -------------------------
    def setup_ui(self):
        # Make the entire window scrollable:
        self.scroll = ScrollableFrame(self.root)
        self.scroll.pack(fill="both", expand=True)

        # Put ALL existing UI into scroll.inner instead of root
        container = self.scroll.inner

        # 1) Connection
        conn_frame = ttk.LabelFrame(container, text="1. Communication Setup")
        conn_frame.pack(fill="x", padx=10, pady=5)

        configs = [("Port:", "COM5"), ("Baud:", "1000000"), ("Model:", "SMS/STS")]
        self.inputs = {}
        for i, (lbl, default) in enumerate(configs):
            ttk.Label(conn_frame, text=lbl).grid(row=0, column=i * 2, padx=5, pady=5)
            ent = ttk.Entry(conn_frame, width=12)
            ent.insert(0, default)
            ent.grid(row=0, column=i * 2 + 1, padx=5)
            self.inputs[lbl] = ent

        self.btn_connect = ttk.Button(conn_frame, text="Connect", command=self.toggle_connection)
        self.btn_connect.grid(row=0, column=6, padx=20)

        # 2) Tabs
        self.tabs = ttk.Notebook(container)
        self.tabs.pack(fill="both", expand=True, padx=10, pady=5)

        self.tab_ctrl = ttk.Frame(self.tabs)
        self.tab_config = ttk.Frame(self.tabs)
        self.tabs.add(self.tab_ctrl, text="Control & Monitoring")
        self.tabs.add(self.tab_config, text="EEPROM / ID Management")

        self.init_control_tab()
        self.init_config_tab()

        # Ensure scroll region updates after full layout
        self.root.after(200, lambda: self.scroll.canvas.configure(scrollregion=self.scroll.canvas.bbox("all")))

    def init_control_tab(self):
        # Active Servo ID selection & Ping
        top_f = ttk.Frame(self.tab_ctrl)
        top_f.pack(fill="x", pady=5)

        ttk.Label(top_f, text="Active Servo ID:").pack(side="left", padx=10)
        self.active_id = ttk.Spinbox(top_f, from_=0, to=253, width=6)
        self.active_id.set(self.MOTOR_IDS[0] if self.MOTOR_IDS else 1)
        self.active_id.pack(side="left")

        ttk.Button(top_f, text="Ping Servo", command=self.ping_servo).pack(side="left", padx=10)

        ttk.Separator(self.tab_ctrl).pack(fill="x", padx=10, pady=6)

        # Position Command
        m_frame = ttk.LabelFrame(self.tab_ctrl, text="Position Command")
        m_frame.pack(fill="x", padx=10, pady=5)

        ttk.Label(m_frame, text="Target (0-4095):").grid(row=0, column=0, padx=5, pady=10)
        self.pos_slider = ttk.Scale(m_frame, from_=0, to=4095, orient="horizontal")
        self.pos_slider.set(self.HOME_POS)
        self.pos_slider.grid(row=0, column=1, sticky="ew", padx=10)

        ttk.Button(m_frame, text="Move ACTIVE ID", command=self.write_pos_active).grid(row=0, column=2, padx=10)
        ttk.Button(m_frame, text="Move SELECTED (ticked)", command=self.write_pos_selected).grid(row=0, column=3, padx=10)

        ttk.Button(m_frame, text=f"HOME ALL (Pos={self.HOME_POS})", command=self.home_all).grid(row=0, column=4, padx=10)
        ttk.Button(m_frame, text=f"HOME SELECTED (Pos={self.HOME_POS})", command=self.home_selected).grid(row=0, column=5, padx=10)

        m_frame.columnconfigure(1, weight=1)

        # Torque & Safety
        t_frame = ttk.LabelFrame(self.tab_ctrl, text="Torque & Safety")
        t_frame.pack(fill="x", padx=10, pady=5)

        ttk.Button(t_frame, text="DISABLE TORQUE (Active)", command=lambda: self.set_torque_single(0)) \
            .grid(row=0, column=0, padx=10, pady=10)
        ttk.Button(t_frame, text="ENABLE TORQUE (Active)", command=lambda: self.set_torque_single(1)) \
            .grid(row=0, column=1, padx=10, pady=10)

        ttk.Button(t_frame, text="DISABLE TORQUE (Selected)", command=lambda: self.set_torque_selected(0)) \
            .grid(row=0, column=2, padx=10, pady=10)
        ttk.Button(t_frame, text="ENABLE TORQUE (Selected)", command=lambda: self.set_torque_selected(1)) \
            .grid(row=0, column=3, padx=10, pady=10)

        self.lbl_status = ttk.Label(t_frame, text="Status: Unknown", font=("Arial", 10, "bold"))
        self.lbl_status.grid(row=1, column=0, columnspan=4, padx=10, pady=5)

        # Monitoring
        f_frame = ttk.LabelFrame(self.tab_ctrl, text="Monitoring")
        f_frame.pack(fill="x", padx=10, pady=5)

        self.lbl_data = ttk.Label(
            f_frame,
            text="Active -> Pos: -- | Speed: -- | Volt: -- | Temp: --",
            font=("Courier", 12)
        )
        self.lbl_data.pack(pady=10)

        self.btn_mon = ttk.Button(f_frame, text="Start Monitoring", command=self.toggle_monitor)
        self.btn_mon.pack(pady=5)

        # 7-motor table
        multi_frame = ttk.LabelFrame(self.tab_ctrl, text="7 Motor Control (Tick to Select Motors) + Wrap Counter")
        multi_frame.pack(fill="x", padx=10, pady=10)

        self.motor_entries = {}  # sid -> widgets

        # Header
        ttk.Label(multi_frame, text="Sel").grid(row=0, column=0, padx=5)
        ttk.Label(multi_frame, text="Row").grid(row=0, column=1, padx=5)
        ttk.Label(multi_frame, text="Servo ID").grid(row=0, column=2, padx=5)
        ttk.Label(multi_frame, text="CW Angle").grid(row=0, column=3, padx=5)
        ttk.Label(multi_frame, text="").grid(row=0, column=4, padx=5)
        ttk.Label(multi_frame, text="CCW Angle").grid(row=0, column=5, padx=5)
        ttk.Label(multi_frame, text="").grid(row=0, column=6, padx=5)
        ttk.Label(multi_frame, text="Current Pos").grid(row=0, column=7, padx=5)
        ttk.Label(multi_frame, text="Turns").grid(row=0, column=8, padx=5)

        # Rows
        for idx, sid in enumerate(self.MOTOR_IDS):
            row = idx + 1

            var = tk.BooleanVar(value=True if idx == 0 else False)
            self.sel_vars[sid] = var
            ttk.Checkbutton(multi_frame, variable=var).grid(row=row, column=0, padx=5, pady=4)

            ttk.Label(multi_frame, text=str(row)).grid(row=row, column=1, padx=5, pady=4)
            ttk.Label(multi_frame, text=str(sid)).grid(row=row, column=2, padx=5, pady=4)

            cw_entry = ttk.Entry(multi_frame, width=8)
            cw_entry.insert(0, "5")
            cw_entry.grid(row=row, column=3, padx=5, pady=4)

            ttk.Button(
                multi_frame,
                text="CW",
                command=lambda s=sid, e=cw_entry: self.rotate_single_motor(s, float(e.get()), "CW"),
            ).grid(row=row, column=4, padx=5, pady=4)

            ccw_entry = ttk.Entry(multi_frame, width=8)
            ccw_entry.insert(0, "5")
            ccw_entry.grid(row=row, column=5, padx=5, pady=4)

            ttk.Button(
                multi_frame,
                text="CCW",
                command=lambda s=sid, e=ccw_entry: self.rotate_single_motor(s, float(e.get()), "CCW"),
            ).grid(row=row, column=6, padx=5, pady=4)

            pos_label = ttk.Label(multi_frame, text="--", width=10)
            pos_label.grid(row=row, column=7, padx=5, pady=4)

            turns_label = ttk.Label(multi_frame, text="0", width=8)
            turns_label.grid(row=row, column=8, padx=5, pady=4)

            self.motor_entries[sid] = {
                "cw": cw_entry,
                "ccw": ccw_entry,
                "pos_label": pos_label,
                "turns_label": turns_label
            }

        # Group buttons
        group_frame = ttk.Frame(multi_frame)
        group_frame.grid(row=len(self.MOTOR_IDS) + 1, column=0, columnspan=9, pady=15)

        ttk.Button(group_frame, text="Select ALL", command=self.select_all).pack(side="left", padx=10)
        ttk.Button(group_frame, text="Select NONE", command=self.select_none).pack(side="left", padx=10)
        ttk.Button(group_frame, text="Rotate SELECTED CW", command=lambda: self.rotate_selected("CW")).pack(side="left", padx=10)
        ttk.Button(group_frame, text="Rotate SELECTED CCW", command=lambda: self.rotate_selected("CCW")).pack(side="left", padx=10)

        ttk.Button(group_frame, text="Reset Turns (Selected)", command=self.reset_turns_selected).pack(side="left", padx=10)
        ttk.Button(group_frame, text="Reset Turns (All)", command=self.reset_turns_all).pack(side="left", padx=10)

        # ── Grasp / Release Sequence ─────────────────────────────────────
        seq_frame = ttk.LabelFrame(multi_frame, text="Grasp / Release Sequence  (edit Motor IDs and Angles below)")
        seq_frame.grid(row=len(self.MOTOR_IDS) + 2, column=0, columnspan=9, pady=10, padx=5, sticky="ew")

        # ── editable parameter grid ──────────────────────────────────────
        # columns: Finger | Motor ID | Angle (°) | Wait after (s)
        cfg_grid = ttk.Frame(seq_frame)
        cfg_grid.pack(fill="x", padx=10, pady=(6, 2))

        headers = ["Finger", "Motor ID", "Angle (°)", "Wait after (s)"]
        for col, h in enumerate(headers):
            ttk.Label(cfg_grid, text=h, font=("Arial", 9, "bold")).grid(
                row=0, column=col, padx=8, pady=2, sticky="w")

        # Default values: (finger_label, motor_id, angle_deg, wait_after_sec)
        seq_defaults = [
            ("Thumb DIP",  "1",  "33.2", "5"),
            ("Index DIP",  "15", "34.0", "1"),
            ("Middle DIP", "3",  "38.0", "0"),
            ("Ring DIP",   "5",  "36.7", "5"),
            ("Pinky DIP",  "11", "26.5", "0"),
        ]

        # Store entry widgets so sequences can read them
        # self.seq_entries[i] = {"id": Entry, "angle": Entry, "wait": Entry}
        self.seq_entries = []

        for row_i, (finger, mid, angle, wait) in enumerate(seq_defaults, start=1):
            ttk.Label(cfg_grid, text=finger, width=12).grid(row=row_i, column=0, padx=8, pady=3, sticky="w")

            id_e = ttk.Entry(cfg_grid, width=6)
            id_e.insert(0, mid)
            id_e.grid(row=row_i, column=1, padx=8, pady=3)

            ang_e = ttk.Entry(cfg_grid, width=8)
            ang_e.insert(0, angle)
            ang_e.grid(row=row_i, column=2, padx=8, pady=3)

            wait_e = ttk.Entry(cfg_grid, width=6)
            wait_e.insert(0, wait)
            wait_e.grid(row=row_i, column=3, padx=8, pady=3)

            self.seq_entries.append({"id": id_e, "angle": ang_e, "wait": wait_e})

        ttk.Label(seq_frame,
                  text="Grasp order: Thumb → Index → Middle+Ring → Pinky  |  Release order: reversed",
                  font=("Arial", 8), foreground="gray").pack(pady=(0, 4))

        btn_row = ttk.Frame(seq_frame)
        btn_row.pack(pady=8)

        self.btn_grasp = ttk.Button(
            btn_row,
            text="▶  Grasp Can",
            command=self.run_grasp_sequence
        )
        self.btn_grasp.pack(side="left", padx=20)

        self.btn_release = ttk.Button(
            btn_row,
            text="↩  Release Can",
            command=self.run_release_sequence
        )
        self.btn_release.pack(side="left", padx=20)

    def init_config_tab(self):
        id_frame = ttk.LabelFrame(self.tab_config, text="DANGER: Change Servo ID")
        id_frame.pack(fill="x", padx=10, pady=10)

        ttk.Label(id_frame, text="Current ID:").grid(row=0, column=0, padx=5, pady=10)
        self.old_id = ttk.Entry(id_frame, width=6)
        self.old_id.grid(row=0, column=1)

        ttk.Label(id_frame, text="New ID:").grid(row=0, column=2, padx=5)
        self.new_id = ttk.Entry(id_frame, width=6)
        self.new_id.grid(row=0, column=3)

        ttk.Button(id_frame, text="Flash New ID", command=self.change_id).grid(row=0, column=4, padx=20)
        ttk.Label(id_frame, text="*Servo will reboot after ID change", foreground="red").grid(
            row=1, column=0, columnspan=5
        )

    # -------------------------
    # Selection helpers
    # -------------------------
    def get_selected_ids(self):
        return [sid for sid in self.MOTOR_IDS if self.sel_vars.get(sid) and self.sel_vars[sid].get()]

    def select_all(self):
        for sid in self.MOTOR_IDS:
            self.sel_vars[sid].set(True)

    def select_none(self):
        for sid in self.MOTOR_IDS:
            self.sel_vars[sid].set(False)

    def reset_turns_selected(self):
        ids = self.get_selected_ids()
        if not ids:
            messagebox.showwarning("No Selection", "Tick at least one motor.")
            return
        for sid in ids:
            self.rev_count[sid] = 0
            if sid in self.motor_entries:
                self.motor_entries[sid]["turns_label"].config(text="0")

    def reset_turns_all(self):
        for sid in self.MOTOR_IDS:
            self.rev_count[sid] = 0
            if sid in self.motor_entries:
                self.motor_entries[sid]["turns_label"].config(text="0")

    # -------------------------
    # Connection
    # -------------------------
    def toggle_connection(self):
        if not self.connected:
            port = self.inputs["Port:"].get().strip()
            try:
                baud = int(self.inputs["Baud:"].get().strip())
            except ValueError:
                messagebox.showerror("Input Error", "Baud must be a number")
                return

            self.portHandler = PortHandler(port)
            if self.portHandler.setBaudRate(baud):
                model = self.inputs["Model:"].get()
                self.servo = sms_sts(self.portHandler) if "SMS" in model else scscl(self.portHandler)
                self.connected = True
                self.btn_connect.config(text="Disconnect")
                self.lbl_status.config(text="Status: Connected", foreground="green")
            else:
                messagebox.showerror("Error", "Port Failed")
        else:
            self.is_monitoring = False
            time.sleep(0.05)
            try:
                if self.portHandler:
                    self.portHandler.closePort()
            except Exception:
                pass

            self.connected = False
            self.btn_connect.config(text="Connect")
            self.lbl_status.config(text="Status: Disconnected", foreground="black")

            for sid in self.MOTOR_IDS:
                if sid in self.motor_entries:
                    self.motor_entries[sid]["pos_label"].config(text="--")

    def ping_servo(self):
        if not self.connected:
            return
        sid = int(self.active_id.get())
        res, err = self.servo.ping(sid)
        if res == COMM_SUCCESS:
            messagebox.showinfo("Ping", f"Servo ID {sid} detected!")
        else:
            messagebox.showwarning("Ping", f"No response from ID {sid}")

    # -------------------------
    # Torque Control
    # -------------------------
    def set_torque_single(self, state: int):
        if not self.connected:
            return

        sid = int(self.active_id.get())
        res, err = self.servo.write1ByteTxRx(sid, 40, state)
        if res == COMM_SUCCESS:
            txt = "Torque OFF (Manual)" if state == 0 else "Torque ON (Lock)"
            self.lbl_status.config(text=f"Status: ID {sid} -> {txt}", foreground="blue")
        else:
            self.lbl_status.config(text=f"Status: Failed torque cmd to ID {sid}", foreground="red")

    def set_torque_selected(self, state: int):
        if not self.connected:
            return

        ids = self.get_selected_ids()
        if not ids:
            messagebox.showwarning("No Selection", "Tick at least one motor.")
            return

        ok = 0
        for sid in ids:
            res, err = self.servo.write1ByteTxRx(sid, 40, state)
            if res == COMM_SUCCESS:
                ok += 1

        txt = "Torque OFF (Loose)" if state == 0 else "Torque ON (Lock)"
        color = "green" if ok == len(ids) else "orange"
        self.lbl_status.config(text=f"Status: {txt} for selected | Success: {ok}/{len(ids)}", foreground=color)

    # -------------------------
    # Move Position helpers
    # -------------------------
    def _move_to_position(self, sid: int, pos: int):
        self.servo.write1ByteTxRx(sid, 40, 1)
        pos = int(pos) % self.WRAP_RANGE

        if isinstance(self.servo, sms_sts):
            self.servo.WritePosEx(sid, pos, 1500, 50)
        else:
            self.servo.WritePos(sid, pos, 0, 1500)

    def write_pos_active(self):
        if not self.connected:
            return
        sid = int(self.active_id.get())
        pos = int(self.pos_slider.get())
        self._move_to_position(sid, pos)

    def write_pos_selected(self):
        if not self.connected:
            return
        ids = self.get_selected_ids()
        if not ids:
            messagebox.showwarning("No Selection", "Tick at least one motor.")
            return
        pos = int(self.pos_slider.get())
        for sid in ids:
            self._move_to_position(sid, pos)

    def home_all(self):
        if not self.connected:
            return
        for sid in self.MOTOR_IDS:
            self._move_to_position(sid, self.HOME_POS)
        self.lbl_status.config(text=f"Status: HOME ALL -> moved to Pos={self.HOME_POS}", foreground="green")

    def home_selected(self):
        if not self.connected:
            return
        ids = self.get_selected_ids()
        if not ids:
            messagebox.showwarning("No Selection", "Tick at least one motor.")
            return
        for sid in ids:
            self._move_to_position(sid, self.HOME_POS)
        self.lbl_status.config(text=f"Status: HOME Selected ({len(ids)}) -> Pos={self.HOME_POS}", foreground="green")

    # -------------------------
    # EEPROM / ID Change
    # -------------------------
    def change_id(self):
        if not self.connected:
            return
        try:
            old = int(self.old_id.get())
            nxt = int(self.new_id.get())
            if not (0 <= nxt <= 253):
                raise ValueError
            if messagebox.askyesno("Confirm", f"Change ID from {old} to {nxt}?"):
                res, err = self.servo.write1ByteTxRx(old, 5, nxt)
                if res == COMM_SUCCESS:
                    messagebox.showinfo("Success", "ID Changed. Update MOTOR_IDS in code if needed.")
                else:
                    messagebox.showerror("Error", "Write Failed.")
        except Exception:
            messagebox.showerror("Input Error", "Enter valid IDs (0-253)")

    # -------------------------
    # Monitoring
    # -------------------------
    def toggle_monitor(self):
        if not self.connected:
            return

        self.is_monitoring = not self.is_monitoring
        self.btn_mon.config(text="Stop Monitoring" if self.is_monitoring else "Start Monitoring")

        if self.is_monitoring:
            threading.Thread(target=self.monitor_active_id, daemon=True).start()
            threading.Thread(target=self.monitor_all_motors, daemon=True).start()

    def monitor_active_id(self):
        while self.is_monitoring and self.connected:
            sid = int(self.active_id.get())
            try:
                pos, speed, res, err = self.servo.ReadPosSpeed(sid)
                volt, res_v, _ = self.servo.read1ByteTxRx(sid, 65)
                temp, res_t, _ = self.servo.read1ByteTxRx(sid, 66)

                if res == COMM_SUCCESS:
                    def _upd():
                        self.lbl_data.config(
                            text=f"Active -> Pos: {pos} | Speed: {speed} | Volt: {volt/10.0}V | Temp: {temp}C"
                        )
                        if err != 0:
                            self.lbl_status.config(text=f"ALARM: Error Bit {err}", foreground="red")
                    self.root.after(0, _upd)
            except Exception:
                pass

            time.sleep(0.15)

    def monitor_all_motors(self):
        while self.is_monitoring and self.connected:
            for sid in self.MOTOR_IDS:
                try:
                    pos, speed, res, err = self.servo.ReadPosSpeed(sid)
                    if sid in self.motor_entries:
                        if res == COMM_SUCCESS:
                            self.root.after(
                                0,
                                lambda s=sid, p=pos: self.motor_entries[s]["pos_label"].config(text=str(p)),
                            )
                        else:
                            self.root.after(0, lambda s=sid: self.motor_entries[s]["pos_label"].config(text="NA"))

                        turns = self.rev_count.get(sid, 0)
                        self.root.after(0, lambda s=sid, t=turns: self.motor_entries[s]["turns_label"].config(text=str(t)))

                except Exception:
                    if sid in self.motor_entries:
                        self.root.after(0, lambda s=sid: self.motor_entries[s]["pos_label"].config(text="NA"))

            time.sleep(0.15)

    # -------------------------
    # Rotation with WRAP + turn counting
    # -------------------------
    def rotate_single_motor(self, sid: int, angle_deg: float, direction: str = "CW"):
        if not self.connected:
            messagebox.showwarning("Error", "Not connected")
            return

        steps = int((angle_deg / 360.0) * 4095)

        self.servo.write1ByteTxRx(sid, 40, 1)

        current_pos, speed, res, err = self.servo.ReadPosSpeed(sid)
        if res != COMM_SUCCESS:
            print(f"Warning: Failed to read position of ID {sid}, falling back to HOME_POS ({self.HOME_POS})")
            current_pos = self.HOME_POS

        if direction.upper() == "CW":
            raw = current_pos + steps
            if raw >= self.WRAP_RANGE:
                wraps = raw // self.WRAP_RANGE
                self.rev_count[sid] = self.rev_count.get(sid, 0) + wraps
            target = raw % self.WRAP_RANGE
        else:
            raw = current_pos - steps
            if raw < 0:
                wraps = (-raw + self.WRAP_RANGE - 1) // self.WRAP_RANGE
                self.rev_count[sid] = self.rev_count.get(sid, 0) - wraps
            target = raw % self.WRAP_RANGE

        if isinstance(self.servo, sms_sts):
            self.servo.WritePosEx(sid, target, 1500, 50)
        else:
            self.servo.WritePos(sid, target, 0, 1500)

        if sid in self.motor_entries:
            # Must update UI from main thread
            self.root.after(0, lambda s=sid, v=str(self.rev_count.get(sid, 0)):
                            self.motor_entries[s]["turns_label"].config(text=v))

    def _set_status(self, text, color="blue"):
        """Thread-safe status label update."""
        self.root.after(0, lambda: self.lbl_status.config(text=text, foreground=color))

    def _read_seq_config(self):
        """
        Read Motor ID, Angle, and Wait values from the sequence entry widgets.
        Returns a list of dicts: [{"id": int, "angle": float, "wait": float}, ...]
        Order: Thumb(0), Index(1), Middle(2), Ring(3), Pinky(4)
        Raises ValueError with a descriptive message on bad input.
        """
        fingers = ["Thumb DIP", "Index DIP", "Middle DIP", "Ring DIP", "Pinky DIP"]
        result = []
        for i, (finger, entry) in enumerate(zip(fingers, self.seq_entries)):
            try:
                mid = int(entry["id"].get().strip())
            except ValueError:
                raise ValueError(f"{finger}: Motor ID must be an integer.")
            try:
                angle = float(entry["angle"].get().strip())
            except ValueError:
                raise ValueError(f"{finger}: Angle must be a number.")
            try:
                wait = float(entry["wait"].get().strip())
            except ValueError:
                raise ValueError(f"{finger}: Wait must be a number.")
            result.append({"id": mid, "angle": angle, "wait": wait})
        return result

    # -------------------------
    # Grasp Can Sequence
    # -------------------------
    def run_grasp_sequence(self):
        if not self.connected:
            messagebox.showwarning("Not Connected", "Please connect to the servo bus first.")
            return

        try:
            cfg = self._read_seq_config()
        except ValueError as e:
            messagebox.showerror("Config Error", str(e))
            return

        thumb, index_, middle, ring, pinky = cfg

        self.root.after(0, lambda: self.btn_grasp.config(state="disabled", text="⏳ Grasping…"))
        self.root.after(0, lambda: self.btn_release.config(state="disabled"))

        def _sequence():
            try:
                # Step 1 – Thumb
                self._set_status(f"Grasp: Step 1 – Thumb DIP (ID {thumb['id']}) {thumb['angle']}° ACW…")
                self.rotate_single_motor(thumb["id"], thumb["angle"], "CCW")

                if thumb["wait"] > 0:
                    self._set_status(f"Grasp: Waiting {thumb['wait']} s (thumb contacting can)…")
                    time.sleep(thumb["wait"])

                # Step 2 – Index
                self._set_status(f"Grasp: Step 2 – Index DIP (ID {index_['id']}) {index_['angle']}° ACW…")
                self.rotate_single_motor(index_["id"], index_["angle"], "CCW")

                if index_["wait"] > 0:
                    self._set_status(f"Grasp: Waiting {index_['wait']} s…")
                    time.sleep(index_["wait"])

                # Step 3 – Middle + Ring back-to-back
                self._set_status(
                    f"Grasp: Step 3 – Middle DIP (ID {middle['id']}) {middle['angle']}° ACW "
                    f"& Ring DIP (ID {ring['id']}) {ring['angle']}° ACW…"
                )
                self.rotate_single_motor(middle["id"], middle["angle"], "CCW")
                self.rotate_single_motor(ring["id"],   ring["angle"],   "CCW")

                wait_mr = max(middle["wait"], ring["wait"])
                if wait_mr > 0:
                    self._set_status(f"Grasp: Waiting {wait_mr} s (fingers gripping and lifting)…")
                    time.sleep(wait_mr)

                # Step 4 – Pinky
                self._set_status(f"Grasp: Step 4 – Pinky DIP (ID {pinky['id']}) {pinky['angle']}° ACW…")
                self.rotate_single_motor(pinky["id"], pinky["angle"], "CCW")

                if pinky["wait"] > 0:
                    time.sleep(pinky["wait"])

                self._set_status("Grasp Sequence: Complete!", "green")

            except Exception as exc:
                self._set_status(f"Grasp Sequence ERROR: {exc}", "red")

            finally:
                self.root.after(0, lambda: self.btn_grasp.config(state="normal", text="▶  Grasp Can"))
                self.root.after(0, lambda: self.btn_release.config(state="normal", text="↩  Release Can"))

        threading.Thread(target=_sequence, daemon=True).start()

    # -------------------------
    # Release Can Sequence (reverse of grasp)
    # -------------------------
    def run_release_sequence(self):
        if not self.connected:
            messagebox.showwarning("Not Connected", "Please connect to the servo bus first.")
            return

        try:
            cfg = self._read_seq_config()
        except ValueError as e:
            messagebox.showerror("Config Error", str(e))
            return

        thumb, index_, middle, ring, pinky = cfg

        self.root.after(0, lambda: self.btn_grasp.config(state="disabled"))
        self.root.after(0, lambda: self.btn_release.config(state="disabled", text="⏳ Releasing…"))

        def _release():
            try:
                # Step 1 – Pinky (remove bottom support first)
                self._set_status(f"Release: Step 1 – Pinky DIP (ID {pinky['id']}) {pinky['angle']}° CW…")
                self.rotate_single_motor(pinky["id"], pinky["angle"], "CW")

                wait_p = pinky["wait"] if pinky["wait"] > 0 else 2
                self._set_status(f"Release: Waiting {wait_p} s…")
                time.sleep(wait_p)

                # Step 2 – Middle + Ring
                self._set_status(
                    f"Release: Step 2 – Middle DIP (ID {middle['id']}) {middle['angle']}° CW "
                    f"& Ring DIP (ID {ring['id']}) {ring['angle']}° CW…"
                )
                self.rotate_single_motor(middle["id"], middle["angle"], "CW")
                self.rotate_single_motor(ring["id"],   ring["angle"],   "CW")

                self._set_status("Release: Waiting 1 s…")
                time.sleep(1)

                # Step 3 – Index
                self._set_status(f"Release: Step 3 – Index DIP (ID {index_['id']}) {index_['angle']}° CW…")
                self.rotate_single_motor(index_["id"], index_["angle"], "CW")

                if index_["wait"] > 0:
                    self._set_status(f"Release: Waiting {index_['wait']} s…")
                    time.sleep(index_["wait"])

                # Step 4 – Thumb
                self._set_status(f"Release: Step 4 – Thumb DIP (ID {thumb['id']}) {thumb['angle']}° CW…")
                self.rotate_single_motor(thumb["id"], thumb["angle"], "CW")

                self._set_status("Release Sequence: Complete! Hand open.", "green")

            except Exception as exc:
                self._set_status(f"Release Sequence ERROR: {exc}", "red")

            finally:
                self.root.after(0, lambda: self.btn_grasp.config(state="normal", text="▶  Grasp Can"))
                self.root.after(0, lambda: self.btn_release.config(state="normal", text="↩  Release Can"))

        threading.Thread(target=_release, daemon=True).start()

    def rotate_selected(self, direction: str = "CW"):
        if not self.connected:
            return

        ids = self.get_selected_ids()
        if not ids:
            messagebox.showwarning("No Selection", "Tick at least one motor.")
            return

        for sid in ids:
            try:
                cw_angle = float(self.motor_entries[sid]["cw"].get())
                ccw_angle = float(self.motor_entries[sid]["ccw"].get())
            except ValueError:
                messagebox.showerror("Input Error", f"Invalid angle entry for Servo ID {sid}")
                return

            if direction.upper() == "CW":
                self.rotate_single_motor(sid, cw_angle, "CW")
            else:
                self.rotate_single_motor(sid, ccw_angle, "CCW")


if __name__ == "__main__":
    root = tk.Tk()
    app = AdvancedSCServoGUI(root)
    root.mainloop()