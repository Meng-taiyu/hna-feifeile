#!/usr/bin/env bash
# 每日自动同步上游飞飞乐底表：有更新才重建网页，无变化只记一行日志。
# 日志：logs/auto_update.log
set -u
cd /home/mengtaiyu1023/hna-feifeile || exit 1
LOG=logs/auto_update.log
PY=/usr/bin/python3
mkdir -p logs

old=$(md5sum data/fm.html 2>/dev/null | cut -d' ' -f1)
if ! $PY update_data.py --fetch >>"$LOG" 2>&1; then
    echo "$(date '+%F %T') ❌ 拉取失败（保留旧数据，网页不受影响）" >>"$LOG"
    exit 1
fi
new=$(md5sum data/fm.html | cut -d' ' -f1)

if [ "$old" != "$new" ]; then
    echo "$(date '+%F %T') 🔄 上游更新，重建网页 + 快照" >>"$LOG"
    $PY build_web.py >>"$LOG" 2>&1 &&
        $PY stats.py --snapshot >>"$LOG" 2>&1 &&
        echo "$(date '+%F %T') ✅ 完成" >>"$LOG"
else
    echo "$(date '+%F %T') — 无变化" >>"$LOG"
fi
