#!/usr/bin/env bash
# Resilient OCR driver (iteration 4 / WP4-09):
#   - batches of <=3 files, --concurrency 1 (hard requirement: keep concurrency <=3)
#   - on billing/timeout failure, auto fallback to single-file retries (3 attempts, backoff)
#   - results land under docs/evidence/iter4/ocr/ for archival + SHA256
# Re-run after the ocr-gateway account is topped up. Path is repo-relative so it
# works from any clone location.
set -u
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || cd "$(dirname "$0")/../../../.." && pwd)"
cd "$REPO_ROOT"
OUT="docs/evidence/iter4/ocr/results"
LOG="docs/evidence/iter4/ocr/driver.log"
mkdir -p "$OUT"
: > "$LOG"
echo "[driver] repo=$REPO_ROOT out=$OUT (batch<=3, concurrency=1)" | tee -a "$LOG"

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
  opendata/api/websocket.py
  opendata/api/pipeline.py
  opendata/api/metrics.py
  opendata/utils/serialization.py
  opendata/api/dependencies.py
  opendata/api/tasks.py
  opendata/pipeline/process_executor.py
  opendata/pipeline/run_ledger.py
  opendata/pipeline/publication_store.py
  opendata/pipeline/jobs.py
  opendata/pipeline/ods_writer.py
  opendata/pipeline/partitions.py
  opendata/data/raw_response_cache.py
  opendata/data/source_policy.py
  opendata/pipeline/watermark.py
)

scan() {
  # $1 = comma-separated paths, $2 = output file, $3 = tag
  local paths="$1" out="$2" tag="$3"
  for attempt in 1 2 3; do
    if timeout 600 ocr scan --path "$paths" --no-summary --no-dedup \
        --format json --output "$out" --concurrency 1 --timeout 20 \
        --background "OpenData 金融数据平台 P0 安全与运行时审查：重点密钥/会话/越权/注入/异步任务生命周期/事务/异常吞没/并发竞态。" \
        >>"$LOG" 2>&1; then
      if [ -f "$out" ]; then
        local n; n=$(python3 -c "import json;print(len(json.load(open('$out')).get('comments',[])))" 2>/dev/null || echo -1)
        # consider success even with 0 comments if json valid; subtask errors tracked separately
        if [ "$n" != "-1" ]; then
          local warns; warns=$(grep -c 'subtask error\|insufficient balance' "$LOG")
          echo "OK[$tag] attempt=$attempt comments=$n ($paths)" | tee -a "$LOG"
          return 0
        fi
      fi
    fi
    echo "RETRY[$tag] attempt=$attempt failed ($paths)" | tee -a "$LOG"
    sleep $((attempt * 10))
  done
  echo "FAILED[$tag] ($paths)" | tee -a "$LOG"
  return 1
}

i=0; batch=0
while [ $i -lt ${#FILES[@]} ]; do
  batch=$((batch+1))
  b=("${FILES[$i]}" "${FILES[$((i+1))]:-}" "${FILES[$((i+2))]:-}")
  paths=""; cnt=0
  for x in "${b[@]}"; do [ -n "$x" ] && { paths="${paths:+$paths,}$x"; cnt=$((cnt+1)); }; done
  bout="$OUT/batch_${batch}.json"
  echo "=== BATCH $batch: $paths ===" | tee -a "$LOG"
  if scan "$paths" "$bout" "B$batch"; then
    # detect subtask errors inside result -> fallback for the missing files
    missing=$(python3 - "$bout" "${b[@]}" <<'PY'
import json,sys,os
out=sys.argv[1]; wanted=[p for p in sys.argv[2:] if p]
try:
    d=json.load(open(out))
except Exception:
    print("\n".join(wanted)); sys.exit()
warns=json.dumps(d.get("warnings",[]))
covered={c.get("path") for c in d.get("comments",[])}
# a file with a subtask error won't necessarily appear; check warnings text
miss=[p for p in wanted if p in warns and p not in covered]
# simpler: if any warning mentions insufficient/error, re-run each file not producing comments
if "insufficient balance" in warns or "scan_subtask_error" in warns:
    miss=[p for p in wanted if p not in covered]
print("\n".join(miss))
PY
)
    if [ -n "$missing" ]; then
      echo "FALLBACK batch $batch to single-file for: $(echo $missing | tr '\n' ' ')" | tee -a "$LOG"
      sf=0
      for f in $missing; do
        sf=$((sf+1)); safe=$(echo "$f" | tr '/.' '__')
        scan "$f" "$OUT/single_${batch}_${sf}_${safe}.json" "S${batch}-${sf}" || true
      done
    fi
  else
    # whole batch failed: single-file each
    for f in "${b[@]}"; do [ -n "$f" ] && { safe=$(echo "$f" | tr '/.' '__'); scan "$f" "$OUT/single_${safe}.json" "SINGLE-$f" || true; }; done
  fi
  i=$((i+3))
done
echo "ALL_DONE" | tee -a "$LOG"
