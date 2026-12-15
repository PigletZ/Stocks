"""Preview, archive or extract locally stored manual backups."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.services.backup_archive import archive_manual, extract


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--apply', action='store_true', help='压缩旧副本，默认只预览')
    action.add_argument('--extract', metavar='ARCHIVE', help='归档文件名，含校验和')
    parser.add_argument('--output', help='导出到尚不存在的路径')
    parser.add_argument('--limit', type=int, default=1)
    args = parser.parse_args()
    if bool(args.extract) != bool(args.output):
        parser.error('--extract 和 --output 需要同时提供')
    if args.extract:
        print('Verified SQLite bytes:', extract(args.extract, args.output))
    else:
        result = archive_manual(apply=args.apply, limit=args.limit,
                                progress=lambda status: print(json.dumps(status), flush=True))
        print('Completed' if args.apply else 'Preview', json.dumps(result))


if __name__ == '__main__':
    main()
