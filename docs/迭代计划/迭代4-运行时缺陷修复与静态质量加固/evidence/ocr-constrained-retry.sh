#!/usr/bin/env bash
# Constrained re-scan of overflow files: cap tool-call rounds to keep context small. Serial.
set -u
cd /home/yun/Documents/opendata
OUT=/tmp/ocr-iter4/retry; LOG=/tmp/ocr-iter4/retry.log
mkdir -p "$OUT"; : > "$LOG"
FILES=(
  opendata/api/metrics.py
  opendata/pipeline/watermark.py
  opendata/pipeline/partitions.py
  opendata/pipeline/run_ledger.py
  opendata/pipeline/process_executor.py
  opendata/pipeline/publication_store.py
)
for f in "${FILES[@]}"; do
  safe=$(echo "$f" | tr '/.' '__'); o="$OUT/$safe.json"
  for mt in 6 10; do
    echo "RETRY max-tools=$mt $f" | tee -a "$LOG"
    if timeout 540 ocr scan --path "$f" --no-plan --no-summary --no-dedup \
        --max-tools "$mt" --format json --output "$o" --concurrency 1 --timeout 25 \
        --background "OpenData 金融数据平台高风险文件，聚焦真实 bug 与安全问题，避免大范围跨文件检索。" \
        >>"$LOG" 2>&1 && [ -f "$o" ]; then
      n=$(python3 -c "import json;print(len(json.load(open('$o')).get('comments',[])))" 2>/dev/null||echo 0)
      echo "DONE max-tools=$mt $f comments=$n" | tee -a "$LOG"; break
    fi
    rm -f "$o"; echo "retry-failed mt=$mt $f" | tee -a "$LOG"; sleep 5
  done
done
echo "RETRY_ALL_DONE" | tee -a "$LOG"
