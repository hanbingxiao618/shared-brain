#!/usr/bin/env python3
"""通用模型池路由骨架:只做选源决策,不发模型请求。

思路:用户只选档位(auto/fast/balanced/max),不选商家;同名模型多来源合并;
排序 = 快过期优先 -> priority 小优先。真实调用由使用者接自己的
OpenAI 兼容客户端完成,API Key 只从环境变量读,永不写进配置文件。

用法:
  router.py routes [--pool pool.example.json]     # 列各档候选源
  router.py pick <档位> <任务描述...>              # 干跑选源(不发请求)
  router.py classify <任务描述...>                 # auto 判档演示
"""
import json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TIERS = {"fast": 0, "balanced": 1, "max": 2}
EASY = ("摘要", "总结", "分类", "改写", "翻译", "提取", "只回复", "错别字")
HARD = ("代码", "审查", "挑错", "推理", "证明", "架构", "方案", "debug", "bug", "重构")

def load_pool(path):
    pool = json.loads(Path(path).read_text(encoding="utf-8"))
    assert isinstance(pool, list), "pool 须为 JSON 数组"
    return [e for e in pool if e.get("enabled", True) and e.get("route", True)]

def classify(prompt):
    """极简关键词判档:难活升极致,简单活降快速,其余均衡。"""
    if any(k in prompt for k in HARD):
        return 2
    if any(k in prompt for k in EASY) and len(prompt) < 500:
        return 0
    return 1

def _rank(e):
    # 快过期优先(有 expires 的排前面且越早越前),其次 priority 小优先
    return (0, e["expires"]) if e.get("expires") else (1, "9999-12-31"), e.get("priority", 99)

def candidates(pool, tier):
    return sorted((e for e in pool if e.get("tier") == tier), key=_rank)

def main(argv):
    pool_path = HERE / "pool.example.json"
    if "--pool" in argv:
        i = argv.index("--pool"); pool_path = argv[i + 1]; argv = argv[:i] + argv[i + 2:]
    if not argv:
        print(__doc__); return 2
    cmd, args = argv[0], argv[1:]
    pool = load_pool(pool_path)
    if cmd == "routes":
        for name, tier in TIERS.items():
            src = candidates(pool, tier)
            print(f"{name}(tier{tier}): {len(src)} 个候选源")
            for e in src:
                print(f"  - {e['provider']}/{e['model']} priority={e.get('priority')} expires={e.get('expires')}")
    elif cmd == "classify":
        tier = classify(" ".join(args))
        print(json.dumps({"tier": tier, "name": [k for k, v in TIERS.items() if v == tier][0]}, ensure_ascii=False))
    elif cmd == "pick":
        mode, prompt = args[0], " ".join(args[1:])
        tier = classify(prompt) if mode == "auto" else TIERS[mode]
        src = candidates(pool, tier)
        if not src:
            print(json.dumps({"error": f"tier{tier} 无可用源"}, ensure_ascii=False)); return 1
        e = src[0]
        print(json.dumps({"mode": mode, "tier": tier, "provider": e["provider"],
                          "model": e["model"], "note": "干跑选源,未发请求;真实调用请接自己的客户端,Key 走环境变量"},
                         ensure_ascii=False))
    else:
        print(__doc__); return 2
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
