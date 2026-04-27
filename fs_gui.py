import tkinter as tk
from tkinter import ttk, messagebox
import socket
import re
import threading
import time
import subprocess
import sys
import os
import platform  # 新增：用于判断操作系统
import configparser  # 新增：用于读取配置文件

class FreeSWITCHStreamer:
    def __init__(self, root, rtmp_host="172.16.16.70"):
        self.root = root
        self.rtmp_host = rtmp_host
        self.root.title("FreeSWITCH 推流工具 + 多 ASR 服务管理")
        self.root.geometry("1100x800")

        # ========== 1. 通话列表区域 ==========
        self.title_label = tk.Label(root, text="1. 选择要推流的通道", font=("微软雅黑", 12, "bold"), anchor="w")
        self.title_label.pack(fill=tk.X, padx=10, pady=(10, 0))

        self.tree_frame = tk.Frame(root)
        self.tree_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        columns = ("uuid", "direction", "number", "other_party")
        self.tree = ttk.Treeview(self.tree_frame, columns=columns, show="headings", height=12)
        self.tree.heading("uuid", text="通道 UUID")
        self.tree.heading("direction", text="方向")
        self.tree.heading("number", text="本端号码")
        self.tree.heading("other_party", text="对端号码")
        self.tree.column("uuid", width=380, anchor=tk.CENTER)
        self.tree.column("direction", width=80, anchor=tk.CENTER)
        self.tree.column("number", width=180, anchor=tk.CENTER)
        self.tree.column("other_party", width=180, anchor=tk.CENTER)

        v_scrollbar = ttk.Scrollbar(self.tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=v_scrollbar.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        v_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        # ========== 2. 推流控制区域 ==========
        self.control_frame = tk.LabelFrame(root, text="2. 推流控制", font=("微软雅黑", 12, "bold"), padx=10, pady=10)
        self.control_frame.pack(fill=tk.X, padx=10, pady=10)

        self.frm_info = tk.Frame(self.control_frame)
        self.frm_info.pack(fill=tk.X, pady=5)
        tk.Label(self.frm_info, text="当前通道 UUID:", font=("微软雅黑", 10)).pack(side=tk.LEFT)
        self.lbl_uuid = tk.Label(self.frm_info, text="未选择", fg="gray", font=("微软雅黑", 10, "bold"))
        self.lbl_uuid.pack(side=tk.LEFT, padx=5)

        self.frm_port = tk.Frame(self.control_frame)
        self.frm_port.pack(fill=tk.X, pady=5)
        tk.Label(self.frm_port, text="目标 RTMP 端口:", font=("微软雅黑", 10)).pack(side=tk.LEFT)
        self.entry_port = tk.Entry(self.frm_port, font=("微软雅黑", 10), width=10)
        self.entry_port.insert(0, "1935")
        self.entry_port.pack(side=tk.LEFT, padx=5)
        tk.Label(self.frm_port, text="(推流到该端口，需与 ASR 服务端口一致)", fg="gray", font=("微软雅黑", 9)).pack(side=tk.LEFT)

        self.frm_btns = tk.Frame(self.control_frame)
        self.frm_btns.pack(fill=tk.X, pady=10)
        self.btn_start = tk.Button(self.frm_btns, text="开始推流", command=self.start_stream,
                                   bg="#4CAF50", fg="white", font=("微软雅黑", 11, "bold"), padx=30, state=tk.DISABLED)
        self.btn_start.pack(side=tk.LEFT, padx=5)
        self.btn_stop = tk.Button(self.frm_btns, text="停止推流", command=self.stop_stream,
                                  bg="#FF9800", fg="white", font=("微软雅黑", 11, "bold"), padx=30, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.LEFT, padx=5)
        # 新增：停止所有推流按钮
        self.btn_stop_all = tk.Button(self.frm_btns, text="停止所有推流", command=self.stop_all_streams,
                                      bg="#f44336", fg="white", font=("微软雅黑", 11, "bold"), padx=30)
        self.btn_stop_all.pack(side=tk.LEFT, padx=5)

        # ========== 3. rtmp_web_relay 服务管理区域（自动启动） ==========
        self.relay_frame = tk.LabelFrame(root, text="3. rtmp_web_relay 服务管理（自动启动）", font=("微软雅黑", 12, "bold"), padx=10, pady=10)
        self.relay_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        self.relay_info = tk.Label(self.relay_frame, text="自动检测 inbound 通道并启动服务 | RTMP端口:41300-41500 | WS端口:41600-41800",
                                   font=("微软雅黑", 9), fg="gray")
        self.relay_info.pack(fill=tk.X, pady=2)

        self.relay_tree_frame = tk.Frame(self.relay_frame)
        self.relay_tree_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        relay_columns = ("uuid", "phone", "rtmp_port", "ws_port", "pid", "status", "action")
        self.relay_tree = ttk.Treeview(self.relay_tree_frame, columns=relay_columns, show="headings", height=4)
        self.relay_tree.heading("uuid", text="通道 UUID")
        self.relay_tree.heading("phone", text="号码")
        self.relay_tree.heading("rtmp_port", text="RTMP端口")
        self.relay_tree.heading("ws_port", text="WS端口")
        self.relay_tree.heading("pid", text="PID")
        self.relay_tree.heading("status", text="状态")
        self.relay_tree.heading("action", text="操作")
        self.relay_tree.column("uuid", width=250, anchor=tk.CENTER)
        self.relay_tree.column("phone", width=80, anchor=tk.CENTER)
        self.relay_tree.column("rtmp_port", width=80, anchor=tk.CENTER)
        self.relay_tree.column("ws_port", width=80, anchor=tk.CENTER)
        self.relay_tree.column("pid", width=80, anchor=tk.CENTER)
        self.relay_tree.column("status", width=80, anchor=tk.CENTER)
        self.relay_tree.column("action", width=80, anchor=tk.CENTER)

        relay_v_scroll = ttk.Scrollbar(self.relay_tree_frame, orient=tk.VERTICAL, command=self.relay_tree.yview)
        self.relay_tree.configure(yscrollcommand=relay_v_scroll.set)
        self.relay_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        relay_v_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.relay_tree.bind("<ButtonRelease-1>", self.on_relay_tree_click)

        # ========== 4. 多 ASR 服务管理区域 ==========
        self.asr_frame = tk.LabelFrame(root, text="4. 多 RTMP 语音识别服务 (ASR) 管理", font=("微软雅黑", 12, "bold"), padx=10, pady=10)
        self.asr_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        self.frm_add = tk.Frame(self.asr_frame)
        self.frm_add.pack(fill=tk.X, pady=5)
        tk.Label(self.frm_add, text="端口:", font=("微软雅黑", 10)).pack(side=tk.LEFT)
        self.entry_new_port = tk.Entry(self.frm_add, width=8)
        self.entry_new_port.pack(side=tk.LEFT, padx=5)
        tk.Label(self.frm_add, text="声道:", font=("微软雅黑", 10)).pack(side=tk.LEFT, padx=(10,0))
        self.channel_var = tk.StringVar(value="left")
        self.channel_combo = ttk.Combobox(self.frm_add, textvariable=self.channel_var, values=["left", "right"], state="readonly", width=6)
        self.channel_combo.pack(side=tk.LEFT, padx=5)
        self.btn_add_asr = tk.Button(self.frm_add, text="添加 ASR 服务", command=self.add_asr_service,
                                     bg="#2196F3", fg="white", font=("微软雅黑", 10, "bold"))
        self.btn_add_asr.pack(side=tk.LEFT, padx=10)
        self.btn_stop_all_asr = tk.Button(self.frm_add, text="停止所有 ASR 服务", command=self.stop_all_asr_services,
                                          bg="#f44336", fg="white", font=("微软雅黑", 10, "bold"))
        self.btn_stop_all_asr.pack(side=tk.LEFT, padx=10)

        self.asr_tree_frame = tk.Frame(self.asr_frame)
        self.asr_tree_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        asr_columns = ("port", "channel", "pid", "status", "action")
        self.asr_tree = ttk.Treeview(self.asr_tree_frame, columns=asr_columns, show="headings", height=6)
        self.asr_tree.heading("port", text="端口")
        self.asr_tree.heading("channel", text="声道")
        self.asr_tree.heading("pid", text="进程 PID")
        self.asr_tree.heading("status", text="状态")
        self.asr_tree.heading("action", text="操作")
        self.asr_tree.column("port", width=80, anchor=tk.CENTER)
        self.asr_tree.column("channel", width=80, anchor=tk.CENTER)
        self.asr_tree.column("pid", width=100, anchor=tk.CENTER)
        self.asr_tree.column("status", width=80, anchor=tk.CENTER)
        self.asr_tree.column("action", width=100, anchor=tk.CENTER)

        asr_v_scroll = ttk.Scrollbar(self.asr_tree_frame, orient=tk.VERTICAL, command=self.asr_tree.yview)
        self.asr_tree.configure(yscrollcommand=asr_v_scroll.set)
        self.asr_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        asr_v_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.asr_tree.bind("<ButtonRelease-1>", self.on_asr_tree_click)

        # 状态栏
        self.status_label = tk.Label(root, text="就绪", bd=1, relief=tk.SUNKEN, anchor=tk.W)
        self.status_label.pack(side=tk.BOTTOM, fill=tk.X)

        # ========== 4. 初始化变量 ==========
        self.running = True
        self.selected_uuid = None
        self.asr_services = []          # ASR 服务列表
        self.stream_records = []        # 新增：记录推过流的 (uuid, port)

        # ========== 5. rtmp_web_relay 服务管理 ==========
        self.relay_services = []        # rtmp_web_relay 服务列表
        self.known_uuids = set()        # 已处理过的通道 UUID
        # 端口范围
        self.rtmp_port_range = (41300, 41500)
        self.ws_port_range = (41600, 41800)
        # 已占用的端口
        self.used_rtmp_ports = set()
        self.used_ws_ports = set()

        self.refresh_thread = threading.Thread(target=self.auto_refresh_loop, daemon=True)
        self.refresh_thread.start()

        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

    # ========== FreeSWITCH 交互（保持不变） ==========
    def exec_fs_cli(self, command: str, timeout: int = 10) -> dict:
        fs_cli_path = "C:/Program Files/FreeSWITCH/fs_cli"
        cmd = [fs_cli_path, "-x", command]
        result = {"success": False, "output": "", "error": ""}
        try:
            process = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                text=True,
                encoding="utf-8",
                errors="ignore"
            )
            result["output"] = process.stdout.strip()
            result["error"] = process.stderr.strip()
            if process.returncode == 0:
                result["success"] = True
        except subprocess.TimeoutExpired:
            result["error"] = f"命令执行超时（超过 {timeout} 秒）"
        except FileNotFoundError:
            result["error"] = f"fs_cli 不存在，请检查路径：{fs_cli_path}"
        except PermissionError:
            result["error"] = "权限不足，无法执行 fs_cli"
        except Exception as e:
            result["error"] = f"未知错误：{str(e)}"
        return result

    def send_fs_cmd(self, cmd):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(2)
            sock.connect(("127.0.0.1", 8021))
            sock.recv(4096)
            sock.send(b"auth ClueCon\n\n")
            sock.recv(4096)
            full_cmd = f"api {cmd}\n\n".encode('utf-8')
            sock.send(full_cmd)
            header = b""
            while b"\n\n" not in header:
                header += sock.recv(1)
            cl = re.search(rb"Content-Length:\s*(\d+)", header)
            body = ""
            if cl:
                body_len = int(cl.group(1))
                body = sock.recv(body_len).decode("utf-8", errors="ignore")
            sock.close()
            return body
        except Exception as e:
            return f"ERROR: {str(e)}"

    def get_channels(self):
        body = self.send_fs_cmd("show channels")
        if not body or "ERROR" in body:
            return []
        lines = [line.strip() for line in body.split('\n') if line.strip()]
        if len(lines) < 2:
            return []
        headers = [h.strip().lower() for h in lines[0].split(',')]
        get_idx = lambda key: headers.index(key) if key in headers else -1
        idx_uuid = get_idx('uuid')
        idx_dir = get_idx('direction')
        idx_cid = get_idx('cid_num') if get_idx('cid_num') != -1 else get_idx('caller')
        idx_dest = get_idx('dest') if get_idx('dest') != -1 else get_idx('callee_num')
        channels = []
        for line in lines[1:]:
            if 'total' in line.lower():
                continue
            parts = line.split(',')
            if len(parts) < len(headers):
                continue
            channels.append({
                "uuid": parts[idx_uuid] if idx_uuid != -1 else "N/A",
                "direction": parts[idx_dir] if idx_dir != -1 else "N/A",
                "number": parts[idx_dest] if (parts[idx_dir] == 'inbound' and idx_dest != -1) else (parts[idx_cid] if idx_cid != -1 else "N/A"),
                "other": parts[idx_cid] if (parts[idx_dir] == 'inbound' and idx_cid != -1) else (parts[idx_dest] if idx_dest != -1 else "N/A")
            })
        return channels

    def update_ui(self, channels):
        saved_uuid = self.selected_uuid
        for item in self.tree.get_children():
            self.tree.delete(item)
        uuid_to_item = {}
        for ch in channels:
            item_id = self.tree.insert("", tk.END, values=(ch["uuid"], ch["direction"], ch["number"], ch["other"]))
            uuid_to_item[ch["uuid"]] = item_id
        if saved_uuid and saved_uuid in uuid_to_item:
            self.tree.selection_set(uuid_to_item[saved_uuid])
            self.selected_uuid = saved_uuid
            self.lbl_uuid.config(text=saved_uuid, fg="blue")
            self.btn_start.config(state=tk.NORMAL)
            self.btn_stop.config(state=tk.NORMAL)
        elif saved_uuid:
            self.selected_uuid = None
            self.lbl_uuid.config(text="未选择", fg="gray")
            self.btn_start.config(state=tk.DISABLED)
            self.btn_stop.config(state=tk.DISABLED)
        self.status_label.config(text=f"最后更新：{time.strftime('%Y-%m-%d %H:%M:%S')} | 在线通道：{len(channels)}")

    def on_select(self, event):
        selected_items = self.tree.selection()
        if selected_items:
            item = self.tree.item(selected_items[0])
            self.selected_uuid = item['values'][0]
            self.lbl_uuid.config(text=self.selected_uuid, fg="blue")
            self.btn_start.config(state=tk.NORMAL)
            self.btn_stop.config(state=tk.NORMAL)
        else:
            self.selected_uuid = None
            self.lbl_uuid.config(text="未选择", fg="gray")
            self.btn_start.config(state=tk.DISABLED)
            self.btn_stop.config(state=tk.DISABLED)

    # ========== 推流控制（修改 start_stream 和 stop_stream） ==========
    def start_stream(self):
        port = self.entry_port.get().strip()
        if not port.isdigit():
            messagebox.showerror("错误", "端口必须是数字")
            return
        port = int(port)
        res = self.exec_fs_cli(f"uuid_record {self.selected_uuid} start rtmp://{self.rtmp_host}:{port}/live/stream audio_codec=aac samplerate=44100 channels=2 video_codec=none")
        if res["success"]:
            # 记录推流 (uuid, port) 避免重复记录
            record = {"uuid": self.selected_uuid, "port": port}
            if record not in self.stream_records:
                self.stream_records.append(record)
            messagebox.showinfo("成功", f"推流已启动\n{res['output']}")
            self.status_label.config(text=f"推流中：{len(self.stream_records)} 路活跃流")
        else:
            messagebox.showerror("失败", f"推流启动失败\n错误：{res['error']}\n输出：{res['output']}")

    def stop_stream(self):
        if not self.selected_uuid:
            messagebox.showwarning("提示", "请先选择通道")
            return
        port_str = self.entry_port.get().strip()
        if not port_str.isdigit():
            messagebox.showerror("错误", "端口必须是数字")
            return
        port = int(port_str)
        res = self.exec_fs_cli(f"uuid_record {self.selected_uuid} stop rtmp://{self.rtmp_host}:{port}/live/stream")
        # 从记录中移除该项
        record = {"uuid": self.selected_uuid, "port": port}
        if record in self.stream_records:
            self.stream_records.remove(record)
        messagebox.showinfo("执行结果", f"停止命令已发送\n成功：{res['success']}\n输出：{res['output']}")
        self.status_label.config(text=f"已停止当前推流，剩余活跃流：{len(self.stream_records)}")

    # 新增：停止所有推流
    def stop_all_streams(self):
        if not self.stream_records:
            messagebox.showinfo("提示", "当前没有正在进行的推流")
            return

        # 复制一份记录，避免遍历时修改原列表
        records_to_stop = self.stream_records.copy()
        success_count = 0
        fail_count = 0

        for record in records_to_stop:
            uuid = record["uuid"]
            port = record["port"]
            res = self.exec_fs_cli(f"uuid_record {uuid} stop rtmp://{self.rtmp_host}:{port}/live/stream audio_codec=aac samplerate=44100 channels=2 video_codec=none")
            if res["success"]:
                success_count += 1
                # 从原列表中移除已停止的记录
                if record in self.stream_records:
                    self.stream_records.remove(record)
            else:
                fail_count += 1
                print(f"停止推流失败：{uuid} {port} - {res['error']}")

        self.status_label.config(text=f"已停止所有推流：成功 {success_count} 路，失败 {fail_count} 路")
        messagebox.showinfo("批量停止完成", f"成功停止 {success_count} 路推流，失败 {fail_count} 路。")
        if not self.stream_records:
            self.status_label.config(text="就绪")

    # ========== ASR 服务管理（含端口释放功能） ==========
    def add_asr_service(self):
        port_str = self.entry_new_port.get().strip()
        if not port_str.isdigit():
            messagebox.showerror("错误", "端口必须是数字")
            return
        port = int(port_str)
        for svc in self.asr_services:
            if svc["port"] == port:
                messagebox.showerror("错误", f"端口 {port} 已有 ASR 服务在运行")
                return

        channel = self.channel_var.get()
        script_dir = os.path.dirname(os.path.abspath(__file__))
        server_script = os.path.join(script_dir, "rtmp_server.py")
        if not os.path.exists(server_script):
            messagebox.showerror("错误", f"未找到 rtmp_server.py，请确保文件位于：{server_script}")
            return

        cmd = [sys.executable, server_script, "-p", str(port), "-m", "gui", "-c", channel]
        try:
            creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            proc = subprocess.Popen(cmd, creationflags=creationflags)
            svc_info = {"port": port, "channel": channel, "process": proc, "pid": proc.pid}
            self.asr_services.append(svc_info)
            self.refresh_asr_list()
            self.status_label.config(text=f"已添加 ASR 服务：端口 {port}，声道 {channel}，PID {proc.pid}")
        except Exception as e:
            messagebox.showerror("错误", f"启动 ASR 服务失败：{str(e)}")

    def stop_asr_service(self, port):
        for svc in self.asr_services[:]:
            if svc["port"] == port:
                try:
                    if svc["process"].poll() is None:
                        svc["process"].terminate()
                        try:
                            svc["process"].wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            svc["process"].kill()
                    self.asr_services.remove(svc)
                    self.refresh_asr_list()
                    self.status_label.config(text=f"已停止 ASR 服务：端口 {port}")
                except Exception as e:
                    messagebox.showerror("错误", f"停止服务失败：{str(e)}")
                return
        messagebox.showwarning("警告", f"未找到端口 {port} 对应的服务")

    def stop_all_asr_services(self):
        """停止所有 ASR 服务并强制释放端口（支持 Windows / Linux / macOS）"""
        if not self.asr_services:
            messagebox.showinfo("提示", "当前没有运行中的 ASR 服务")
            return

        # 记录所有服务的端口
        ports_to_release = [svc["port"] for svc in self.asr_services]

        # 1. 停止所有 ASR 进程（优雅终止，不行再强制）
        for svc in self.asr_services[:]:
            try:
                if svc["process"].poll() is None:
                    svc["process"].terminate()
                    try:
                        svc["process"].wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        svc["process"].kill()
            except Exception as e:
                print(f"终止进程 {svc['pid']} 时出错: {e}")
        self.asr_services.clear()
        self.refresh_asr_list()

        # 2. 强制释放端口（通过命令行）
        system = platform.system()
        released_count = 0

        for port in ports_to_release:
            try:
                if system == "Windows":
                    # 查找占用该端口的 PID
                    find_cmd = f'netstat -ano | findstr ":{port}" | findstr "LISTENING"'
                    result = subprocess.run(find_cmd, shell=True, capture_output=True, text=True)
                    lines = result.stdout.strip().split('\n')
                    pids = set()
                    for line in lines:
                        if not line.strip():
                            continue
                        parts = line.split()
                        if len(parts) >= 5:
                            pid = parts[4]  # PID 是最后一列
                            # 确保是数字且不是当前 Python 进程的 PID（避免自杀）
                            if pid.isdigit() and int(pid) != os.getpid():
                                pids.add(pid)
                    for pid in pids:
                        kill_cmd = f'taskkill /PID {pid} /F'
                        subprocess.run(kill_cmd, shell=True, capture_output=True)
                        released_count += 1
                else:  # Linux / macOS
                    # 方法1：使用 fuser（通常可用）
                    fuser_cmd = f'fuser -k -n tcp {port} 2>/dev/null'
                    result = subprocess.run(fuser_cmd, shell=True, capture_output=True)
                    if result.returncode == 0:
                        released_count += 1
                    else:
                        # 如果 fuser 不存在，尝试 lsof + kill
                        lsof_cmd = f'lsof -i:{port} -t 2>/dev/null'
                        result = subprocess.run(lsof_cmd, shell=True, capture_output=True, text=True)
                        pids = result.stdout.strip().split()
                        if pids:
                            for pid in pids:
                                if pid.isdigit() and int(pid) != os.getpid():
                                    subprocess.run(f'kill -9 {pid}', shell=True)
                                    released_count += 1
            except Exception as e:
                print(f"释放端口 {port} 时出错: {e}")

        self.status_label.config(text=f"已停止所有 ASR 服务，并释放了 {released_count} 个端口占用")
        messagebox.showinfo("完成", f"已停止 {len(ports_to_release)} 个 ASR 服务，并强制释放了相关端口。\n若端口仍被占用，请以管理员/root权限运行本程序。")

    def refresh_asr_list(self):
        for item in self.asr_tree.get_children():
            self.asr_tree.delete(item)
        for svc in self.asr_services:
            is_alive = (svc["process"].poll() is None)
            status = "运行中" if is_alive else "已退出"
            self.asr_tree.insert("", tk.END, values=(svc["port"], svc["channel"], svc["pid"], status, "停止"), tags=(str(svc["port"]),))

    def on_asr_tree_click(self, event):
        region = self.asr_tree.identify_region(event.x, event.y)
        if region != "cell":
            return
        column = self.asr_tree.identify_column(event.x)
        if column != "#5":
            return
        item = self.asr_tree.identify_row(event.y)
        if not item:
            return
        port_str = self.asr_tree.item(item, "values")[0]
        port = int(port_str)
        self.stop_asr_service(port)

    # ========== rtmp_web_relay 服务管理 ==========
    def get_available_port(self, port_range, used_ports):
        """获取指定范围内的可用端口"""
        start, end = port_range
        for port in range(start, end + 1):
            if port not in used_ports:
                # 检查端口是否真的可用
                if self.is_port_available(port):
                    return port
        return None

    def is_port_available(self, port):
        """检查端口是否可用"""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(1)
                result = s.connect_ex(('127.0.0.1', port))
                return result != 0
        except:
            return True

    def start_relay_service(self, phone_number, uuid):
        """启动 rtmp_web_relay 服务并触发 FreeSWITCH 推流"""
        # 获取可用端口
        rtmp_port = self.get_available_port(self.rtmp_port_range, self.used_rtmp_ports)
        if not rtmp_port:
            print(f"[错误] 没有可用的 RTMP 端口（范围 {self.rtmp_port_range[0]}-{self.rtmp_port_range[1]}）")
            return None

        ws_port = self.get_available_port(self.ws_port_range, self.used_ws_ports)
        if not ws_port:
            print(f"[错误] 没有可用的 WebSocket 端口（范围 {self.ws_port_range[0]}-{self.ws_port_range[1]}）")
            return None

        script_dir = os.path.dirname(os.path.abspath(__file__))
        relay_script = os.path.join(script_dir, "rtmp_web_relay.py")
        if not os.path.exists(relay_script):
            print(f"[错误] 未找到 rtmp_web_relay.py，请确保文件位于：{relay_script}")
            return None

        cmd = [
            sys.executable, relay_script,
            "--phone", phone_number,
            "--mode", "gui",
            "--rtmp-port", str(rtmp_port),
            "--ws-port", str(ws_port),
            "--channel", "left",
            "--speaker-role", "customer"
        ]

        try:
            creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            proc = subprocess.Popen(cmd, creationflags=creationflags)
            # 记录服务信息
            relay_info = {
                "uuid": uuid,
                "phone": phone_number,
                "rtmp_port": rtmp_port,
                "ws_port": ws_port,
                "process": proc,
                "pid": proc.pid
            }
            self.relay_services.append(relay_info)
            self.used_rtmp_ports.add(rtmp_port)
            self.used_ws_ports.add(ws_port)
            self.refresh_relay_list()
            print(f"[成功] 已启动 rtmp_web_relay 服务：号码 {phone_number}, RTMP {rtmp_port}, WS {ws_port}, PID {proc.pid}")

            # 等待一小会儿让服务启动，然后触发 FreeSWITCH 推流
            time.sleep(1)
            res = self.exec_fs_cli(f"uuid_record {uuid} start rtmp://{self.rtmp_host}:{rtmp_port}/live/stream audio_codec=aac samplerate=44100 channels=2 video_codec=none")
            if res["success"]:
                print(f"[成功] FreeSWITCH 推流已启动：rtmp://{self.rtmp_host}:{rtmp_port}/live/stream")
                # 记录推流信息
                self.stream_records.append({"uuid": uuid, "port": rtmp_port})
            else:
                print(f"[警告] FreeSWITCH 推流启动失败：{res['error']}")
                print(f"[提示] 命令输出：{res['output']}")

            return relay_info
        except Exception as e:
            print(f"[错误] 启动 rtmp_web_relay 服务失败：{str(e)}")
            return None

    def stop_relay_service(self, uuid):
        """停止指定的 rtmp_web_relay 服务"""
        for svc in self.relay_services[:]:
            if svc["uuid"] == uuid:
                try:
                    # 先停止 FreeSWITCH 推流
                    rtmp_port = svc["rtmp_port"]
                    res = self.exec_fs_cli(f"uuid_record {uuid} stop rtmp://{self.rtmp_host}:{rtmp_port}/live/stream")
                    if res["success"]:
                        print(f"[成功] FreeSWITCH 推流已停止：rtmp://{self.rtmp_host}:{rtmp_port}/live/stream")
                    # 从 stream_records 中移除
                    self.stream_records = [r for r in self.stream_records if not (r["uuid"] == uuid and r["port"] == rtmp_port)]

                    # 停止进程
                    if svc["process"].poll() is None:
                        svc["process"].terminate()
                        try:
                            svc["process"].wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            svc["process"].kill()
                    # 释放端口
                    self.used_rtmp_ports.discard(rtmp_port)
                    self.used_ws_ports.discard(svc["ws_port"])
                    self.relay_services.remove(svc)
                    self.refresh_relay_list()
                    print(f"[成功] 已停止 rtmp_web_relay 服务：UUID {uuid}")
                except Exception as e:
                    print(f"[错误] 停止 rtmp_web_relay 服务失败：{str(e)}")
                return

    def stop_all_relay_services(self):
        """停止所有 rtmp_web_relay 服务"""
        for svc in self.relay_services[:]:
            try:
                if svc["process"].poll() is None:
                    svc["process"].terminate()
                    try:
                        svc["process"].wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        svc["process"].kill()
            except Exception as e:
                print(f"终止进程 {svc['pid']} 时出错: {e}")
        # 清空
        self.relay_services.clear()
        self.used_rtmp_ports.clear()
        self.used_ws_ports.clear()
        self.refresh_relay_list()

    def refresh_relay_list(self):
        """刷新 rtmp_web_relay 服务列表（需要先创建 tree 组件）"""
        if hasattr(self, 'relay_tree'):
            for item in self.relay_tree.get_children():
                self.relay_tree.delete(item)
            for svc in self.relay_services:
                is_alive = (svc["process"].poll() is None)
                status = "运行中" if is_alive else "已退出"
                self.relay_tree.insert("", tk.END, values=(
                    svc["uuid"], svc["phone"], svc["rtmp_port"],
                    svc["ws_port"], svc["pid"], status, "停止"
                ), tags=(svc["uuid"],))

    def on_relay_tree_click(self, event):
        """处理 rtmp_web_relay 列表点击事件"""
        if not hasattr(self, 'relay_tree'):
            return
        region = self.relay_tree.identify_region(event.x, event.y)
        if region != "cell":
            return
        column = self.relay_tree.identify_column(event.x)
        if column != "#7":  # 操作列
            return
        item = self.relay_tree.identify_row(event.y)
        if not item:
            return
        uuid = self.relay_tree.item(item, "values")[0]
        self.stop_relay_service(uuid)

    def check_new_inbound_channels(self, channels):
        """检查新的 inbound 通道并自动启动服务，清理已断开的通道"""
        current_uuids = set()
        for ch in channels:
            uuid = ch["uuid"]
            current_uuids.add(uuid)
            # 只处理 inbound 通道
            if ch["direction"].lower() == "inbound":
                if uuid not in self.known_uuids:
                    # 新的 inbound 通道
                    self.known_uuids.add(uuid)
                    phone = ch["number"]
                    print(f"[检测] 发现新 inbound 通道：UUID {uuid}, 号码 {phone}")
                    self.start_relay_service(phone, uuid)

        # 检查已断开的通道
        disconnected = self.known_uuids - current_uuids
        for uuid in disconnected:
            self.known_uuids.discard(uuid)
            # 停止对应的服务
            self.stop_relay_service(uuid)

        # 清理所有已不存在通道的推流记录（包括手动启动的推流）
        records_to_remove = []
        for record in self.stream_records:
            uuid = record["uuid"]
            if uuid not in current_uuids:
                # 通道已经不存在了，停止推流
                port = record["port"]
                print(f"[清理] 通道 {uuid} 已断开，停止推流（端口 {port}）")
                self.exec_fs_cli(f"uuid_record {uuid} stop rtmp://{self.rtmp_host}:{port}/live/stream")
                records_to_remove.append(record)

        # 从记录中移除
        for record in records_to_remove:
            if record in self.stream_records:
                self.stream_records.remove(record)

    def on_closing(self):
        # 关闭前先停止所有推流（可选，避免 FreeSWITCH 残留）
        if self.stream_records:
            self.stop_all_streams()
        # 停止所有 ASR 服务
        if self.asr_services:
            self.stop_all_asr_services()
        # 停止所有 rtmp_web_relay 服务
        if self.relay_services:
            self.stop_all_relay_services()
        self.running = False
        self.root.destroy()

    def auto_refresh_loop(self):
        while self.running:
            try:
                channels = self.get_channels()
                # 更新 UI
                self.root.after(0, self.update_ui, channels)
                # 检查新的 inbound 通道
                self.root.after(0, self.check_new_inbound_channels, channels)
                # 刷新 relay 服务状态
                self.root.after(0, self.refresh_relay_list)
            except Exception as e:
                print("刷新出错：", str(e))
            time.sleep(1)


def load_config():
    """加载配置文件"""
    config = configparser.ConfigParser()
    config_file = "fs_gui_config.ini"
    
    # 检查配置文件是否存在
    if os.path.exists(config_file):
        config.read(config_file, encoding='utf-8')
        rtmp_host = config.get('DEFAULT', 'rtmp_host', fallback='172.16.16.70')
        return rtmp_host
    else:
        # 创建默认配置文件
        config['DEFAULT'] = {
            'rtmp_host': '172.16.16.70',
            'description': 'FreeSWITCH 推流工具配置文件'
        }
        with open(config_file, 'w', encoding='utf-8') as f:
            config.write(f)
        print(f"[提示] 已创建默认配置文件 {config_file}")
        return '172.16.16.70'


if __name__ == "__main__":
    rtmp_host = load_config()
    root = tk.Tk()
    app = FreeSWITCHStreamer(root, rtmp_host=rtmp_host)
    root.mainloop()