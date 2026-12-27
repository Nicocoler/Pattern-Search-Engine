"""从仓库根运行 python -m scripts.pse_research --help。仅查询，JSON 输出至标准输出。"""

import argparse
import json

from backend.app.pse.common import PseError
from backend.app.pse.research import export_samples, search_samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("start", "end", "stock", "origin", "grade", "pattern", "digest"):
        parser.add_argument("--" + name, default="")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--export", type=int, default=0, help="导出本页前 N 个有效样本（最多 40）")
    parser.add_argument("--period", choices=("daily", "weekly", "monthly"), default="daily")
    opts = vars(parser.parse_args())
    n, period = opts.pop("export"), opts.pop("period")
    if not 0 <= n <= 40 or opts["offset"] < 0:
        parser.error("offset 必须非负，export 取 0～40")
    try:
        result = search_samples(**opts)
        if n:
            ids = [r["sample_id"] for r in result.pop("items") if r["sample_id"]][:n]
            result["selection"] = export_samples(ids, period) if ids else None
    except PseError as exc:
        parser.error(exc.message)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
