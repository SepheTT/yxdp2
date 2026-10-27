"""取证进程门禁：不读敏感文件，不写工作区外，不接外网。"""
import sys
import os
# 丢弃进程继承环境映射，后续库仅可访问此空白内存映射。
os.environ = {}
from pathlib import Path
ROOT=Path(__file__).resolve().parents[4]
sys.dont_write_bytecode=True
def audit(event,args):
    if event=='open' and isinstance(args[0],(str,bytes)):
        p=Path(str(args[0])); parts=[x.lower() for x in p.parts]
        if any(x.startswith('.env') or x in ('secrets','credentials','tokens','token','key','keys') or (p.suffix not in ('.py','.pyc') and any(z in x for z in ('token','key','jwt','credential'))) or ('secret' in x and p.suffix not in ('.py','.pyc')) for x in parts):
            raise PermissionError('禁止敏感文件访问')
        mode,flags=args[1:3]
        writing=(isinstance(mode,str) and any(x in mode for x in 'wax+')) or (isinstance(flags,int) and flags & 3)
        if writing and not p.resolve().is_relative_to(ROOT):raise PermissionError('禁止工作区外写入')
    if event=='socket.connect':
        addr=args[1]
        if not isinstance(addr,tuple) or addr[:2] not in [('127.0.0.1',8000),('127.0.0.1',5432)]:
            raise PermissionError('只允许本机后端和指定 PG')
sys.addaudithook(audit)
