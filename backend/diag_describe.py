"""用 VLM 详细描述截图内容，排查页面识别问题"""
try:
    import ctypes
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from app.core.vlm import get_default_engine

vlm = get_default_engine()

prompt = """分析这张Boss直聘职位详情页截图：
1. 页面布局：左侧是职位列表，右侧是职位详情面板。请确认「立即沟通」按钮在左侧还是右侧？
2. 「立即沟通」按钮的中心像素坐标 [x,y]（截图左上角为原点）？
3. 「立即沟通」按钮所在区域：left(0-900) / middle(900-1200) / right(1200-1936)？
4. 截图尺寸是 1936x1048，按钮的 x 坐标应该 > 1000 才在右侧详情面板
只返回JSON：{"button_side":"left/right", "button_pos":[x,y], "button_region":"left/middle/right", "confidence":"high/medium/low"}"""

import sys
shot = sys.argv[1] if len(sys.argv) > 1 else r"E:\desktop\简历\boss_auto\backend\data\screenshots\diag_flow_detail.png"
print(f"分析截图: {shot}")
r = vlm._call_with_retry(shot, prompt)
import json
print(json.dumps(r, ensure_ascii=False, indent=2))
