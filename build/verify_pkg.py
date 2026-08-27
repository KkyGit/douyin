# -*- coding: utf-8 -*-
"""验证 v3.3.26 产物：OCR按钮验证已删除 + current_plan 悬浮窗机制

注意：# 注释不进字节码，只能用字符串常量/docstring 验证。
"""
import tempfile
import os
import types
from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

EXE = r"e:\desktop\简历\boss_auto\dist\BossAuto\BossAuto.exe"


def code_strings(code: types.CodeType, acc: set) -> None:
    for c in code.co_consts:
        if isinstance(c, str):
            acc.add(c)
        elif isinstance(c, types.CodeType):
            code_strings(c, acc)
        elif isinstance(c, tuple):
            # 字典常量键编译为 tuple（BUILD_CONST_KEY_MAP），必须递归
            for x in c:
                if isinstance(x, str):
                    acc.add(x)
        elif isinstance(c, frozenset):
            for x in c:
                if isinstance(x, str):
                    acc.add(x)


ca = CArchiveReader(EXE)
data = ca.extract("PYZ.pyz")
tmp = os.path.join(tempfile.gettempdir(), "verify_pyz.tmp")
with open(tmp, "wb") as f:
    f.write(data)
pyz = ZlibArchiveReader(tmp)

acc: set = set()
code_strings(pyz.extract("app.core.worker"), acc)
# v3.3.26 特征字符串常量：
# - "current_plan"：status() 的字典键（plan 机制）
# - "点击「立即沟通」"：盲点 STEP 消息（原 OCR 验证消息已删）
# - "点击漂移未发出"：click_failed 的 plan reason
has_plan = any("current_plan" in s for s in acc)
has_blind = any("点击「立即沟通」" in s for s in acc)
has_fail = any("点击漂移未发出" in s for s in acc)
no_btn_verify = not any("btn-verify" in s for s in acc)
no_verify_method = not any("_verify_communicate_button" in s for s in acc)

acc2: set = set()
code_strings(pyz.extract("app.core.action"), acc2)
has_guard = any("CLICK_DRIFT" in s for s in acc2)
os.remove(tmp)

print(("PASS " if has_plan else "FAIL ") + "worker: current_plan 悬浮窗机制已打包")
print(("PASS " if has_blind else "FAIL ") + "worker: 盲点点按钮 STEP 已打包")
print(("PASS " if has_fail else "FAIL ") + "worker: click_failed plan 反馈已打包")
print(("PASS " if no_btn_verify else "FAIL ") + "worker: OCR 按钮验证日志已删除")
print(("PASS " if no_verify_method else "FAIL ") + "worker: OCR 验证方法名已删除")
print(("PASS " if has_guard else "FAIL ") + "action: 点击落点守卫埋点已打包")

cfg = r"e:\desktop\简历\boss_auto\dist\BossAuto\_internal\config\default.yaml"
with open(cfg, encoding="utf-8") as f:
    text = f.read()
print(("PASS " if "3.3.26" in text else "FAIL ") + " config: 版本号 3.3.26")
