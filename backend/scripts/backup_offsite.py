"""加密上传校验过的副本，或用独立机器上的私钥验证恢复。"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.job_monitor import tracked_job
from app.services.offsite_backup import configuration, upload, verify


@tracked_job('backup-offsite')
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--object', help='独立恢复机器可指定异地文件名')
    parser.add_argument('--sha256', help='独立恢复所用的密文 SHA-256')
    parser.add_argument('--source-sha256', help='独立恢复所用的原件 SHA-256')
    args = parser.parse_args()
    try:
        configured = configuration()
        if configured is None:
            parser.error('异地目标与接收公钥尚未配置')
        remote, fingerprint = configured
        if args.object and not args.verify:
            parser.error('--object 仅用于隔离恢复')
        result = verify(remote, name=args.object, digest=args.sha256, source_digest=args.source_sha256) if args.verify else upload(remote, fingerprint)
    except (RuntimeError, ValueError) as error:
        parser.exit(1, f'{error}\n')
    hidden = ('endpoint', 'recipient', 'counts', 'schema')
    print(json.dumps({key: value for key, value in result.items() if key not in hidden}, ensure_ascii=False))


if __name__ == '__main__':
    main()
