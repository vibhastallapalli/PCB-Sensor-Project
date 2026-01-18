import tkinter as tk
from tkinter import ttk
from tkinter import messagebox
import time
import serial
import json
import os
from datetime import datetime
import statistics

# --- MATPLOTLIB (Graphs) ---
try:
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False
    print("⚠️ Matplotlib not found. Run: pip install matplotlib")

# --- CONFIGURATION ---
SERIAL_PORT = 'COM7'   # <--- CHECK PORT
BAUD_RATE = 9600
DATA_FILE = "session_log.json"

# --- DATA MANAGER ---
class SessionManager:
    def __init__(self):
        self.filename = DATA_FILE
        self.sessions = self.load_data()
        
        # If no sessions exist or last one is "closed", start a new one
        if not self.sessions:
            self.start_new_session()
        elif self.sessions[-1]["is_closed"]:
            self.start_new_session()

    def load_data(self):
        if not os.path.exists(self.filename): return []
        try:
            with open(self.filename, 'r') as f: return json.load(f)
        except: return []

    def save_data(self):
        with open(self.filename, 'w') as f:
            json.dump(self.sessions, f, indent=4)

    def start_new_session(self):
        # Create a blank session template
        new_id = len(self.sessions) + 1
        new_session = {
            "id": new_id,
            "date": datetime.now().strftime("%H:%M"),
            "status": "In Progress",  # Success / Incomplete
            "focus_core": 0.0,
            "focus_extra": 0.0,
            "break_core": 0.0,
            "break_extra": 0.0,
            "target_focus": 20, # Default, will update dynamically
            "target_break": 20,
            "is_closed": False  # Closed means break is finished, ready for next session
        }
        self.sessions.append(new_session)
        self.save_data()

    def update_current_session(self, focus, break_time, target_f, target_b, is_focusing):
        if not self.sessions: return
        
        # Get the active session (last one in list)
        current = self.sessions[-1]
        
        # Update Targets (in case user changed settings mid-session)
        current["target_focus"] = target_f
        current["target_break"] = target_b

        # --- FOCUS LOGIC ---
        if focus <= target_f:
            current["focus_core"] = focus
            current["focus_extra"] = 0
        else:
            current["focus_core"] = target_f
            current["focus_extra"] = focus - target_f

        # Check Success Status (Did they hit the goal?)
        if focus >= target_f:
            current["status"] = "✅ SUCCESS"
        else:
            current["status"] = "In Progress..."

        # --- BREAK LOGIC ---
        if break_time <= target_b:
            current["break_core"] = break_time
            current["break_extra"] = 0
        else:
            current["break_core"] = target_b
            current["break_extra"] = break_time - target_b

        # Auto-save occasionally
        self.save_data()

    def close_current_session(self):
        """Called when the user Resumes focus, meaning the previous break is fully done."""
        if self.sessions:
            self.sessions[-1]["is_closed"] = True
            self.save_data()
        self.start_new_session()

# --- TIMER LOGIC ---
class FocusTimer:
    def __init__(self, session_manager):
        self.state = "IDLE"  # <--- CHANGED: Starts in IDLE, waiting for button
        self.manager = session_manager
        self.arduino = None
        self.connect_arduino()
        
        # Settings (Defaults)
        self.target_focus_time = 20    
        self.target_break_time = 20    
        
        # Live Counters
        self.focus_time = 0.0
        self.break_time = 0.0      
        
        # Flags
        self.alarm_start_time = 0
        self.forced_break = False
        self.waiting_for_resume = False  
        self.was_manual_break = False

    def connect_arduino(self):
        try:
            self.arduino = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=0.1)
            time.sleep(2)
            print(f"✅ Connected to {SERIAL_PORT}")
        except Exception:
            print(f"❌ Connection Failed")

    def send_led(self, turn_on):
        if self.arduino and self.arduino.is_open:
            self.arduino.write(b'N' if turn_on else b'F')

    def start_session(self, minutes, seconds):
        """Called when button is clicked"""
        self.target_focus_time = (minutes * 60) + seconds
        self.focus_time = 0.0
        self.break_time = 0.0
        self.state = "FOCUSING"
        self.waiting_for_resume = False
        self.was_manual_break = False
        print(f"Session Started! Target: {self.target_focus_time}s")

    def manual_break(self):
        self.state = "BREAK"
        self.was_manual_break = True
        self.waiting_for_resume = False
        self.send_led(False)

    def manual_resume(self):
        # IMPORTANT: Resume means Session 1 is DONE. Start Session 2.
        self.manager.close_current_session()
        
        # Reset counters for the new session
        self.focus_time = 0
        self.break_time = 0
        
        self.state = "FOCUSING"
        self.waiting_for_resume = False
        self.was_manual_break = False

    def update(self):
        # 1. READ SENSOR
        is_present = False 
        if self.arduino and self.arduino.in_waiting:
            try:
                raw_data = self.arduino.read_all().decode(errors='ignore').strip()
                if raw_data:
                    lines = raw_data.split('\n')
                    if "0" in lines[-1]: is_present = True
                    elif "1" in lines[-1]: is_present = False
            except: pass
        else:
            # If IDLE, we default to False. If Active, we keep True to prevent flicker logic.
            if self.state == "IDLE": is_present = False
            elif self.state == "FOCUSING" or self.state == "ALARM": is_present = True 

        # 2. UPDATE DATABASE LIVE
        if self.state != "IDLE":
            self.manager.update_current_session(
                self.focus_time, 
                self.break_time, 
                self.target_focus_time, 
                self.target_break_time,
                self.state == "FOCUSING"
            )

        # 3. STATE MACHINE
        if self.state == "IDLE":
            return # Wait for user to click Start

        if self.state == "FOCUSING":
            if is_present:
                self.focus_time += 0.1
                if self.focus_time >= self.target_focus_time:
                    self.state = "ALARM"
                    self.alarm_start_time = time.time()
                    # We continue counting focus_time (it becomes Extra Time)
            else:
                self.state = "BREAK"
                self.was_manual_break = False
                self.send_led(False)

        elif self.state == "ALARM":
            if int(time.time() * 5) % 2 == 0: self.send_led(True)
            else: self.send_led(False)
            
            # Continue counting Focus Time (It counts as Extra now)
            self.focus_time += 0.1

            if not is_present:
                self.state = "BREAK"
                self.was_manual_break = False
                self.send_led(False)
            elif time.time() - self.alarm_start_time > 5:
                self.state = "BREAK"
                self.forced_break = True
                self.was_manual_break = False
                self.send_led(False)

        elif self.state == "BREAK":
            if not self.waiting_for_resume:
                self.break_time += 0.1
            
            if is_present:
                if self.was_manual_break:
                    self.waiting_for_resume = True
                else:
                    if not self.forced_break:
                        # Auto Resume -> Close Session 1, Start Session 2
                        self.manual_resume() 
            else:
                self.waiting_for_resume = False
                self.forced_break = False

# --- GUI ---
class StudyApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Smart Timer: Session Manager")
        self.root.geometry("800x600") # Wide for the table
        
        self.manager = SessionManager()
        self.logic = FocusTimer(self.manager)
        
        # Top Bar
        top = ttk.Frame(root); top.pack(fill="x", padx=10, pady=5)
        ttk.Button(top, text="QUIT APP ❌", command=root.destroy).pack(side="right")
        
        # Tabs
        self.tabs = ttk.Notebook(root)
        self.tab_timer = ttk.Frame(self.tabs)
        self.tab_stats = ttk.Frame(self.tabs)
        self.tab_settings = ttk.Frame(self.tabs)
        
        self.tabs.add(self.tab_timer, text=' ⏱️ Timer ')
        self.tabs.add(self.tab_stats, text=' 📊 Session Log ')
        self.tabs.add(self.tab_settings, text=' ⚙️ Settings ')
        self.tabs.pack(expand=1, fill="both")
        
        self.setup_timer_ui()
        self.setup_stats_ui()
        self.setup_settings_ui()
        
        self.update_loop()

    # --- TIMER UI ---
    def setup_timer_ui(self):
        # 1. Input Area (New)
        self.frame_input = ttk.LabelFrame(self.tab_timer, text="Setup Session")
        self.frame_input.pack(pady=10, padx=20, fill="x")
        
        ttk.Label(self.frame_input, text="Min:").pack(side="left", padx=5)
        self.ent_min = ttk.Entry(self.frame_input, width=5)
        self.ent_min.insert(0, "0")
        self.ent_min.pack(side="left")
        
        ttk.Label(self.frame_input, text="Sec:").pack(side="left", padx=5)
        self.ent_sec = ttk.Entry(self.frame_input, width=5)
        self.ent_sec.insert(0, "20")
        self.ent_sec.pack(side="left")
        
        self.btn_start = ttk.Button(self.frame_input, text="START SESSION ▶", command=self.start_click)
        self.btn_start.pack(side="left", padx=20)

        # 2. Main Timer Display
        self.lbl_state = ttk.Label(self.tab_timer, text="IDLE", font=("Arial", 28, "bold"), foreground="gray")
        self.lbl_state.pack(pady=20)
        
        self.lbl_focus = ttk.Label(self.tab_timer, text="Focus: 0.0s", font=("Arial", 20))
        self.lbl_focus.pack()
        
        self.lbl_break = ttk.Label(self.tab_timer, text="Break: 0.0s", font=("Arial", 16))
        self.lbl_break.pack(pady=10)
        
        # 3. Running Controls (Hidden initially)
        self.btn_frame = ttk.Frame(self.tab_timer)
        self.btn_frame.pack(pady=20)
        
        self.btn_break = ttk.Button(self.btn_frame, text="Take Manual Break", command=self.logic.manual_break)
        # Note: We pack/unpack these in the loop based on state
        self.btn_resume = ttk.Button(self.btn_frame, text="RESUME (Start Next Session)", command=self.logic.manual_resume)

        self.lbl_info = ttk.Label(self.tab_timer, text="...", foreground="gray")
        self.lbl_info.pack(side="bottom", pady=20)

    def start_click(self):
        try:
            m = int(self.ent_min.get())
            s = int(self.ent_sec.get())
            self.logic.start_session(m, s)
        except ValueError:
            messagebox.showerror("Error", "Please enter valid numbers")

    # --- SETTINGS UI ---
    def setup_settings_ui(self):
        ttk.Label(self.tab_settings, text="Set Targets", font=("Arial", 14, "bold")).pack(pady=20)
        
        # Inputs (Simplified for brevity)
        f_frame = ttk.Frame(self.tab_settings); f_frame.pack()
        ttk.Label(f_frame, text="Focus (sec): ").pack(side="left")
        self.ent_focus = ttk.Entry(f_frame, width=10); self.ent_focus.pack(side="left")
        self.ent_focus.insert(0, "20")
        
        b_frame = ttk.Frame(self.tab_settings); b_frame.pack(pady=10)
        ttk.Label(b_frame, text="Break (sec): ").pack(side="left")
        self.ent_break = ttk.Entry(b_frame, width=10); self.ent_break.pack(side="left")
        self.ent_break.insert(0, "20")
        
        ttk.Button(self.tab_settings, text="Save", command=self.save_settings).pack(pady=10)

    def save_settings(self):
        try:
            self.logic.target_focus_time = float(self.ent_focus.get())
            self.logic.target_break_time = float(self.ent_break.get())
            messagebox.showinfo("Saved", "Settings Updated")
        except: pass

    # --- STATS UI (THE BIG UPDATE) ---
    def setup_stats_ui(self):
        # 1. THE TABLE (Treeview)
        cols = ("Session", "Status", "Focus (Core)", "Focus (Extra)", "Break (Core)", "Break (Extra)")
        self.tree = ttk.Treeview(self.tab_stats, columns=cols, show='headings', height=8)
        
        # Define Columns
        for col in cols:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=110, anchor="center")
        
        self.tree.pack(fill="x", padx=10, pady=10)
        
        # 2. THE GRAPH (Stacked Bar)
        self.graph_frame = ttk.Frame(self.tab_stats)
        self.graph_frame.pack(fill="both", expand=True, padx=10)
        self.canvas = None

    def refresh_stats(self):
        # Clear Table
        for item in self.tree.get_children():
            self.tree.delete(item)
            
        sessions = self.manager.sessions
        if not sessions: return

        # Populate Table
        for s in sessions:
            # Highlight Logic
            tag = "normal"
            if "SUCCESS" in s["status"]: tag = "success"
            
            self.tree.insert("", "end", values=(
                f"Session {s['id']}",
                s["status"],
                f"{s['focus_core']:.1f}s",
                f"{s['focus_extra']:.1f}s",   # <--- Bold/Special?
                f"{s['break_core']:.1f}s",
                f"{s['break_extra']:.1f}s"    # <--- Bold?
            ), tags=(tag,))

        self.tree.tag_configure("success", foreground="green", font=("Arial", 9, "bold"))

        # Draw Graph (Stacked Bar)
        if not MATPLOTLIB_AVAILABLE: return
        
        ids = [f"S{s['id']}" for s in sessions]
        f_core = [s['focus_core'] for s in sessions]
        f_extra = [s['focus_extra'] for s in sessions]
        b_core = [s['break_core'] for s in sessions]
        b_extra = [s['break_extra'] for s in sessions]

        if self.canvas: self.canvas.get_tk_widget().destroy()
        
        fig = Figure(figsize=(5, 3), dpi=100)
        ax = fig.add_subplot(111)
        
        # Stacked Logic: Bottom=FocusCore, then FocusExtra, then Break...
        ax.bar(ids, f_core, label="Focus", color="green")
        ax.bar(ids, f_extra, bottom=f_core, label="Extra Focus", color="lightgreen")
        # Start break bars on top of focus bars
        bottom_break = [i+j for i,j in zip(f_core, f_extra)]
        ax.bar(ids, b_core, bottom=bottom_break, label="Break", color="blue")
        
        # Extra break on top of everything
        bottom_extra = [i+j for i,j in zip(bottom_break, b_core)]
        ax.bar(ids, b_extra, bottom=bottom_extra, label="Extra Break", color="red")

        ax.legend(fontsize='small')
        
        self.canvas = FigureCanvasTkAgg(fig, master=self.graph_frame)
        self.canvas.draw()
        self.canvas.get_tk_widget().pack(fill="both", expand=True)

    def update_loop(self):
        self.logic.update()
        
        # Toggle UI visibility based on IDLE vs RUNNING
        if self.logic.state == "IDLE":
            self.lbl_state.config(text="IDLE - READY", foreground="gray")
            self.btn_break.pack_forget()
            self.btn_resume.pack_forget()
            # Enable input
            for child in self.frame_input.winfo_children():
                if isinstance(child, ttk.Entry) or isinstance(child, ttk.Button):
                    child.configure(state='normal')
        else:
            # Disable input while running
            for child in self.frame_input.winfo_children():
                if isinstance(child, ttk.Entry) or isinstance(child, ttk.Button):
                    child.configure(state='disabled')
            
            # Show Timer Controls
            if self.logic.waiting_for_resume:
                self.lbl_state.config(text="PAUSED", foreground="orange")
                self.btn_resume.pack(side="left", padx=10)
                self.btn_break.pack_forget()
            else:
                self.btn_resume.pack_forget()
                self.btn_break.pack(side="left")
                
                if self.logic.state == "FOCUSING":
                    self.lbl_state.config(text="FOCUSING", foreground="green")
                elif self.logic.state == "ALARM":
                    self.lbl_state.config(text="SESSION COMPLETE!", foreground="purple")
                else:
                    self.lbl_state.config(text="BREAK", foreground="blue")

        self.lbl_focus.config(text=f"Focus: {self.logic.focus_time:.1f} / {self.logic.target_focus_time}s")
        self.lbl_break.config(text=f"Break: {self.logic.break_time:.1f}s")
        
        # Refresh Stats Table every second (not every 0.1s to save CPU)
        if int(time.time() * 10) % 10 == 0:
            self.refresh_stats()

        self.root.after(100, self.update_loop)

if __name__ == "__main__":
    root = tk.Tk()
    StudyApp(root)
    root.mainloop()