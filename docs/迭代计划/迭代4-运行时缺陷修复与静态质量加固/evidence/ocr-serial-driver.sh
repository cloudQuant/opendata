#!/usr/bin/env bash
# STRICTLY SERIAL OCR scan: one file per ocr invocation, --concurrency 1, no concurrency.
# Resumable: skips files whose JSON already exists. Provider ark-plan / deepseek-v4-flash.
set -u
cd /home/yun/Documents/opendata
OUT=/tmp/ocr-iter4/serial
LOG=/tmp/ocr-iter4/serial.log
mkdir -p "$OUT"; : > "$LOG"
FILES=(
  opendata/core/config.py
  opendata/core/database.py
  opendata/api/auth.py
  opendata/services/data_acquisition.py
  opendata/services/retry_service.py
  opendata/services/script_service.py
  opendata/api/data.py
  opendata/api/settings.py
  opendata/api/tables.py
  opendata/api/published_access.py
  opendata/api/keys.py
  opendata/api/users.py
  opendata/api/dependencies.py
  opendata/api/tasks.py
  opendata/api/websocket.py
  opendata/api/pipeline.py
  opendata/api/metrics.py
  opendata/utils/serialization.py
  opendata/pipeline/process_executor.py
  opendata/pipeline/run_ledger.py
  opendata/pipeline/publication_store.py
  opendata/pipeline/jobs.py
  opendata/pipeline/ods_writer.py
  opendata/pipeline/partitions.py
  opendata/pipeline/watermark.py
  opendata/data/raw_response_cache.py
  opendata/data/source_policy.py
)
total=${#FILES[@]}; i=0
for f in "${FILES[@]}"; do
  i=$((i+1)); safe=$(echo "$f" | tr '/.' '__'); o="$OUT/$safe.json"
  if [ -f "$o" ] && python3 -c "import json,sys;json.load(open('$o'))" 2>/dev/null; then
    echo "[$i/$total] SKIP (done) $f" | tee -a "$LOG"; continue
  fi
  ok=0
  for attempt in 1 2; do
    echo "[$i/$total] SCAN attempt=$attempt $f" | tee -a "$LOG"
    if timeout 480 ocr scan --path "$f" --no-plan --no-summary --no-dedup \
        --format json --output "$o" --concurrency 1 --timeout 25 \
        --background "OpenData 金融数据平台 P0 安全与运行时审查：密钥/会话/越权IDOR/注入/异步任务生命周期/事务/异常吞没/并发竞态。" \
        >>"$LOG" 2>&1 && [ -f "$o" ]; then ok=1; break; fi
    echo "[$i/$total] retry $f after failure" | tee -a "$LOG"; sleep 8
  done
  if [ "$ok" = 1 ]; then
    n=$(python3 -c "import json;print(len(json.load(open('$o')).get('comments',[])))" 2>/dev/null || echo 0)
    echo "[$i/$total] DONE $f comments=$n" | tee -a "$LOG"
  else
    echo "[$i/$total] FAILED $f" | tee -a "$LOG"; rm -f "$o"
  fi
done
echo "SERIAL_ALL_DONE" | tee -a "$LOG"
