#!/usr/bin/python3 -I
"""Per-user registration. No downloads, system changes or changes to the Chrome profile."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

FOLDER=Path(__file__).resolve().parent
BASE=Path.home()/"Library/Application Support"
TARGET=BASE/"Lightboat"
HOST="local.lightboat.bridge"
ID="dahekcjcaklkoiodgbmlfkdakfnlagig"
REG=BASE/"Google/Chrome/NativeMessagingHosts"/(HOST+".json")
ENTRY=TARGET/"bridge.py"
ORIGIN="chrome-extension://"+ID+"/"


def run(remove=False):
    os.umask(0o077)
    if REG.is_symlink() or TARGET.is_symlink() or ENTRY.is_symlink():
        raise SystemExit("拒绝操作符号链接，请检查安装路径。")
    if REG.exists():
        old=json.loads(REG.read_text())
        if old.get("name")!=HOST or old.get("path")!=str(ENTRY) or old.get("allowed_origins")!=[ORIGIN]:
            raise SystemExit("发现其他同名组件，已停止以免覆盖。")
    if remove:
        if REG.exists():
            REG.unlink()
        if ENTRY.exists() and "Lightboat native messaging host" in ENTRY.read_text():
            ENTRY.unlink()
        if TARGET.is_dir() and not any(TARGET.iterdir()):
            TARGET.rmdir()
        print("本机组件已移除。请同时在 chrome://extensions 中移除轻舟。")
        return
    params=json.loads((FOLDER.parent/"extension"/"manifest.json").read_text())
    digits=hashlib.sha256(base64.b64decode(params["key"])).hexdigest()[:32]
    if "".join(chr(97+int(c,16)) for c in digits)!=ID:
        raise SystemExit("扩展 ID 不匹配，未安装。")
    proc=subprocess.run(["/usr/bin/python3","-I",str(FOLDER/"bridge.py"),"--check"])
    if proc.returncode:
        raise SystemExit("没有修改 Chrome，请处理上述提示后再试。")
    TARGET.mkdir(mode=0o700,parents=True,exist_ok=True)
    REG.parent.mkdir(parents=True,exist_ok=True)
    if ENTRY.exists() and "Lightboat native messaging host" not in ENTRY.read_text():
        raise SystemExit("目标路径已被占用。")
    import tempfile
    def write(path,body,mode):
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
            f.write(body)
        os.chmod(f.name,mode)
        os.replace(f.name,path)
    write(ENTRY,(FOLDER/"bridge.py").read_bytes(),0o700)
    record={"name":HOST, "description":"Lightboat local node switcher", "path":str(ENTRY),
            "type":"stdio", "allowed_origins":[ORIGIN]}
    write(REG,json.dumps(record,indent=2).encode(),0o600)
    print("轻舟本机组件已就绪。无需重启 Chrome。")
    print("打开 chrome://extensions，开启开发者模式，点「加载已解压的扩展程序」，选择以下文件夹：")
    print(FOLDER.parent/"extension")


if __name__=="__main__":
    run(sys.argv[1:]==["--remove"])
