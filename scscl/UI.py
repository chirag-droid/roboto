import sys
import os
from PyQt6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, 
                             QHBoxLayout, QPushButton, QLabel, QComboBox, 
                             QLineEdit, QTextEdit, QGroupBox, QGridLayout)
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QIntValidator

# Ensure the script can find the scservo_sdk folder
current_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.append(current_dir)
sys.path.append(os.path.join(current_dir, ".."))

try:
    from scservo_sdk import *
except ImportError:
    print("CRITICAL ERROR: 'scservo_sdk' folder not found. Ensure it's in the same directory.")

class STServoCombinedTool(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("STServo Master Control Tool (PyQt6)")
        self.setGeometry(100, 100, 950, 800)

        # SDK Logic Variables
        self.portHandler = None
        self.packetHandler = None
        self.is_connected = False
        
        # Timer for Live Feedback (Auto-polling)
        self.live_timer = QTimer()
        self.live_timer.timeout.connect(self.auto_read_update)

        self.init_ui()

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)

        # --- 1. Port Configuration ---
        conn_group = QGroupBox("1. Communication Setup")
        conn_layout = QHBoxLayout()
        self.port_combo = QComboBox()
        self.port_combo.addItems(["COM1", "COM3", "COM5", "COM7", "COM53", "/dev/ttyUSB0"])
        self.port_combo.setEditable(True)
        self.baud_combo = QComboBox()
        self.baud_combo.addItems(["1000000", "115200", "57600", "19200"])
        self.btn_connect = QPushButton("Connect Serial")
        self.btn_connect.clicked.connect(self.toggle_connection)
        conn_layout.addWidget(QLabel("Port:"))
        conn_layout.addWidget(self.port_combo)
        conn_layout.addWidget(QLabel("Baud:"))
        conn_layout.addWidget(self.baud_combo)
        conn_layout.addWidget(self.btn_connect)
        conn_group.setLayout(conn_layout)
        main_layout.addWidget(conn_group)

        # --- 2. Live Feedback (Auto-Updated) ---
        fb_group = QGroupBox("Live Feedback (Updates every 500ms)")
        fb_layout = QHBoxLayout()
        self.lbl_cur_pos = QLabel("Current Pos: --")
        self.lbl_cur_spd = QLabel("Current Speed: --")
        # Styling for visibility
        style = "font-size: 20px; color: #0056b3; font-weight: bold; background: #f8f9fa; padding: 10px; border-radius: 5px;"
        self.lbl_cur_pos.setStyleSheet(style)
        self.lbl_cur_spd.setStyleSheet(style)
        fb_layout.addWidget(self.lbl_cur_pos)
        fb_layout.addWidget(self.lbl_cur_spd)
        fb_group.setLayout(fb_layout)
        main_layout.addWidget(fb_group)

        # --- 3. Control Sections ---
        middle_layout = QHBoxLayout()

        # Left Column: Commands
        cmd_group = QGroupBox("2. Manual Commands")
        cmd_grid = QGridLayout()
        
        cmd_grid.addWidget(QLabel("Servo ID:"), 0, 0)
        self.input_id = QLineEdit("1")
        self.input_id.setValidator(QIntValidator(1, 253))
        cmd_grid.addWidget(self.input_id, 0, 1)
        
        cmd_grid.addWidget(QLabel("Goal Pos:"), 1, 0)
        self.input_pos = QLineEdit("512")
        self.input_pos.setValidator(QIntValidator(0, 1023))
        cmd_grid.addWidget(self.input_pos, 1, 1)

        self.btn_read_manual = QPushButton("Read Position Now")
        self.btn_read_manual.setToolTip("Sends a manual read request and logs result to console.")
        self.btn_read_manual.clicked.connect(self.manual_read_pos)
        self.btn_read_manual.setStyleSheet("background-color: #e3f2fd;")
        cmd_grid.addWidget(self.btn_read_manual, 2, 0, 1, 2)

        self.btn_write = QPushButton("Write Goal Position")
        self.btn_write.clicked.connect(self.write_position)
        self.btn_write.setStyleSheet("background-color: #e8f5e9;")
        cmd_grid.addWidget(self.btn_write, 3, 0, 1, 2)
        
        cmd_group.setLayout(cmd_grid)
        middle_layout.addWidget(cmd_group)

        # Right Column: Utilities
        util_group = QGroupBox("3. Utility Tools")
        util_vbox = QVBoxLayout()
        
        self.btn_ping = QPushButton("Ping (Check Status)")
        self.btn_ping.clicked.connect(self.ping_servo)
        util_vbox.addWidget(self.btn_ping)

        self.btn_wheel = QPushButton("Wheel Mode (PWM)")
        self.btn_wheel.clicked.connect(self.set_wheel_mode)
        util_vbox.addWidget(self.btn_wheel)
        
        self.btn_sync = QPushButton("Sync Move (1-10)")
        self.btn_sync.clicked.connect(self.sync_write_action)
        util_vbox.addWidget(self.btn_sync)

        util_group.setLayout(util_vbox)
        middle_layout.addWidget(util_group)
        main_layout.addLayout(middle_layout)

        # --- 4. Console Log ---
        self.log_output = QTextEdit()
        self.log_output.setReadOnly(True)
        self.log_output.setStyleSheet("background-color: #2b2b2b; color: #a9b7c6; font-family: 'Courier New';")
        main_layout.addWidget(QLabel("System Console Log:"))
        main_layout.addWidget(self.log_output)

    # --- Feature Logic ---

    def log(self, text):
        self.log_output.append(f"LOG >> {text}")

    def toggle_connection(self):
        if not self.is_connected:
            port = self.port_combo.currentText()
            baud = int(self.baud_combo.currentText())
            self.portHandler = PortHandler(port)
            self.packetHandler = scscl(self.portHandler) # Using SCSCL protocol from your files
            
            if self.portHandler.openPort() and self.portHandler.setBaudRate(baud):
                self.log(f"Successfully connected to {port}")
                self.btn_connect.setText("Disconnect")
                self.btn_connect.setStyleSheet("background-color: #ffcdd2;")
                self.is_connected = True
                self.live_timer.start(500) # Start Auto-Read
            else:
                self.log("Failed to initialize port.")
        else:
            self.live_timer.stop()
            self.portHandler.closePort()
            self.is_connected = False
            self.btn_connect.setText("Connect Serial")
            self.btn_connect.setStyleSheet("")
            self.log("Port closed.")

    def auto_read_update(self):
        """Logic for the Live Feedback Labels"""
        if not self.is_connected: return
        id_str = self.input_id.text().strip()
        if not id_str: return
        
        try:
            scs_id = int(id_str)
            pos, speed, res, err = self.packetHandler.ReadPosSpeed(scs_id)
            if res == COMM_SUCCESS:
                self.lbl_cur_pos.setText(f"Current Pos: {pos}")
                self.lbl_cur_spd.setText(f"Current Speed: {speed}")
        except:
            pass # Ignore errors during typing

    def manual_read_pos(self):
        """Logic for the Manual Read Button"""
        if not self.is_connected: return
        scs_id = int(self.input_id.text())
        pos, speed, res, err = self.packetHandler.ReadPosSpeed(scs_id)
        
        if res == COMM_SUCCESS:
            self.log(f"MANUAL READ [ID:{scs_id}] -> Position: {pos}, Speed: {speed}")
        else:
            self.log(f"READ ERROR [ID:{scs_id}]: {self.packetHandler.getTxRxResult(res)}")

    def write_position(self):
        if not self.is_connected: return
        scs_id, goal = int(self.input_id.text()), int(self.input_pos.text())
        res, err = self.packetHandler.WritePos(scs_id, goal, 0, 1000)
        self.log(f"WRITE [ID:{scs_id}] to {goal}: {self.packetHandler.getTxRxResult(res)}")

    def ping_servo(self):
        if not self.is_connected: return
        scs_id = int(self.input_id.text())
        model, res, err = self.packetHandler.ping(scs_id)
        if res == COMM_SUCCESS:
            self.log(f"PING SUCCESS: ID {scs_id} is active (Model: {model})")
        else:
            self.log(f"PING FAILED: ID {scs_id} not responding.")

    def set_wheel_mode(self):
        if not self.is_connected: return
        scs_id = int(self.input_id.text())
        res, err = self.packetHandler.PWMMode(scs_id)
        self.log(f"MODE CHANGE: ID {scs_id} set to Wheel/PWM Mode.")

    def sync_write_action(self):
        if not self.is_connected: return
        goal = int(self.input_pos.text())
        for i in range(1, 11):
            self.packetHandler.SyncWritePos(i, goal, 0, 1000)
        self.packetHandler.groupSyncWrite.txPacket()
        self.packetHandler.groupSyncWrite.clearParam()
        self.log(f"SYNC WRITE: Moving IDs 1-10 to {goal}")

if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = STServoCombinedTool()
    window.show()
    sys.exit(app.exec())