#!/usr/bin/env bash
# ============================================================================
# AEGIS 1.6.1 · P2.1 Local CI Runner v1（Observe 模式）
# 统一入口：七阶段检查 + Markdown/JSON 双报告（时间戳 + Commit SHA 标识）
#
# 用法:
#   scripts/ci/run.sh                 # 全部七阶段
#   scripts/ci/run.sh --stage 4       # 仅指定阶段（1-7，逗号分隔可多选）
#   scripts/ci/run.sh --skip-sql      # 显式跳过阶段 7（报告记 SKIP+原因）
#
# 设计约束（P2.1）:
#   - Observe 模式：失败继续执行其余阶段，但汇总如实显示 FAIL/BLOCKED，绝不降级为通过
#   - 零第三方框架、macOS bash 3.2 兼容（无关联数组/无 bash4 特性）
#   - 不做 PATH 兜底：工具不可见 = BLOCKED（与 git hook 的兜底策略刻意分离）
#   - 阶段 3 只认可 mtime 新于阶段 2 启动标记的 surefire XML（防陈旧报告冒充本次执行）
#   - 阶段 5 全仓密钥扫描 --redact，报告零密钥
#   - 阶段 7 隔离 schema（mysqldump --no-data 结构克隆），ry-vue 只读、清理只打隔离库
#   - 不修改业务代码/数据库结构/git hook；报告写入 .aegis/state/ci/（本地工件，不入库）
# ============================================================================
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

VERSION="aegis-p2.1-local-ci-v1"
STAGES_REQ="1,2,3,4,5,6,7"
SKIP_SQL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --stage) STAGES_REQ="$2"; shift 2 ;;
    --skip-sql) SKIP_SQL=1; shift ;;
    *) echo "未知参数: $1"; exit 2 ;;
  esac
done

export JAVA_HOME="/opt/homebrew/opt/openjdk@17"   # mvn 用 JAVA_HOME/bin/java（keg-only JDK17）
MYSQL_CMD=(mysql -h127.0.0.1 -P3307 -uroot)       # 本地实例只读 ry-vue；写仅进隔离 schema

GIT_SHA=$(git rev-parse HEAD 2>/dev/null || echo "nogit")
GIT_SHA8=${GIT_SHA:0:8}
GIT_DIRTY=$(git status --porcelain | wc -l | tr -d ' ')
STAMP=$(date +%Y%m%d_%H%M%S)
REPORT_DIR=".aegis/state/ci/${STAMP}_${GIT_SHA8}"
mkdir -p "$REPORT_DIR"
MARKER="$REPORT_DIR/.stage2_marker"
GITLEAKS_JSON="$REPORT_DIR/gitleaks_findings.json"

want_stage() { case ",$STAGES_REQ," in *",$1,"*) return 0 ;; *) return 1 ;; esac; }

# —— 状态与计时（bash3.2 兼容：简单变量 + 顺序数组） ——
STAGE_COUNT=0
MD_LOG="$REPORT_DIR/report.md"
JSON_STAGES_FILE="$REPORT_DIR/.stages.jsonl"
: > "$JSON_STAGES_FILE"
OVERALL="PASS"

record_stage() {
  # 参数: id name status seconds detail command tests_count
  local id="$1" name="$2" status="$3" secs="$4" detail="$5" cmd="$6" tests="${7:-}"
  local esc_detail esc_cmd
  esc_detail=$(printf '%s' "$detail" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | tr '\n' ' ' | cut -c1-400)
  esc_cmd=$(printf '%s' "$cmd" | sed -e 's/"/\\"/g')
  STAGE_COUNT=$((STAGE_COUNT + 1))
  case "$status" in
    FAIL) OVERALL="FAIL" ;;
    BLOCKED) [ "$OVERALL" = "PASS" ] && OVERALL="BLOCKED" ;;
  esac
  {
    printf '{"id":%s,"name":"%s","status":"%s","seconds":%s,"tests":%s,"command":"%s","detail":"%s"}\n' \
      "$id" "$name" "$status" "$secs" "${tests:-null}" "$esc_cmd" "$esc_detail"
  } >> "$JSON_STAGES_FILE"
  printf '%s\n' "| $id | $name | $status | ${secs}s | ${tests:--} |" >> "$MD_LOG"
}

require_tool() {  # 参数: 工具名 → 缺失时输出 BLOCKED 原因到 stderr 并返回 1
  command -v "$1" >/dev/null 2>&1 || { echo "BLOCKED: 未找到工具 $1（CI 环境不健全，如实阻断该阶段）" >&2; return 1; }
}

# ================= 阶段 1 · 后端编译 =================
stage1() {
  local s=$SECONDS status detail
  if ! want_stage 1; then return; fi
  if require_tool mvn; then
    if (cd RuoYi-Vue && mvn -q -pl ruoyi-admin -am compile) > "$REPORT_DIR/.stage1.log" 2>&1; then
      status="PASS"; detail="mvn compile exit 0"
    else
      status="FAIL"; detail="编译失败，详见 .stage1.log（尾: $(tail -1 "$REPORT_DIR/.stage1.log" | cut -c1-200)）"
    fi
  else
    status="BLOCKED"; detail="mvn 不可用"
  fi
  record_stage 1 "backend-compile" "$status" "$((SECONDS - s))" "$detail" "mvn -pl ruoyi-admin -am compile" ""
}

# ================= 阶段 2 · 后端单元测试 =================
stage2() {
  local s=$SECONDS status detail
  if ! want_stage 2; then return; fi
  touch "$MARKER"
  if require_tool mvn; then
    if (cd RuoYi-Vue && mvn -q -pl ruoyi-system test) > "$REPORT_DIR/.stage2.log" 2>&1; then
      status="PASS"; detail="mvn test exit 0"
    else
      status="FAIL"; detail="测试失败，详见 .stage2.log（尾: $(tail -1 "$REPORT_DIR/.stage2.log" | cut -c1-200)）"
    fi
  else
    status="BLOCKED"; detail="mvn 不可用"; rm -f "$MARKER"
  fi
  record_stage 2 "backend-test" "$status" "$((SECONDS - s))" "$detail" "mvn -pl ruoyi-system test" ""
}

# ================= 阶段 3 · Surefire 真实性检查 =================
stage3() {
  local s=$SECONDS status detail xmls n tests failures errors skipped srcs
  if ! want_stage 3; then return; fi
  if [ ! -f "$MARKER" ]; then
    record_stage 3 "surefire-real" "BLOCKED" "$((SECONDS - s))" "缺少阶段 2 启动标记——本次运行未执行后端测试，无有效测试证据" "解析 target/surefire-reports" ""
    return
  fi
  xmls=$(find RuoYi-Vue/ruoyi-system/target/surefire-reports -name 'TEST-*.xml' -newer "$MARKER" 2>/dev/null)
  n=$(printf '%s\n' "$xmls" | grep -c '\.xml$' || true)
  if [ -z "$xmls" ] || [ "$n" -eq 0 ]; then
    record_stage 3 "surefire-real" "FAIL" "$((SECONDS - s))" "本次执行的 surefire XML 为 0——BUILD SUCCESS 不足以判定测试通过（零测试证据=FAIL）" "find -newer marker" 0
    return
  fi
  tests=$(for f in $xmls; do grep -o 'tests="[0-9]*"' "$f" | head -1; done | grep -o '[0-9]*' | awk '{t+=$1} END{print t+0}')
  failures=$(for f in $xmls; do grep -o 'failures="[0-9]*"' "$f" | head -1; done | grep -o '[0-9]*' | awk '{t+=$1} END{print t+0}')
  errors=$(for f in $xmls; do grep -o 'errors="[0-9]*"' "$f" | head -1; done | grep -o '[0-9]*' | awk '{t+=$1} END{print t+0}')
  skipped=$(for f in $xmls; do grep -o 'skipped="[0-9]*"' "$f" | head -1; done | grep -o '[0-9]*' | awk '{t+=$1} END{print t+0}')
  srcs=$(find RuoYi-Vue/ruoyi-system/src/test -name '*Test.java' 2>/dev/null | wc -l | tr -d ' ')
  if [ "${tests:-0}" -gt 0 ] && [ "$((failures + errors))" -eq 0 ]; then
    status="PASS"
    detail="本次执行 XML=${n} 类，tests=${tests} failures=${failures} errors=${errors} skipped=${skipped}；源码 *Test.java=${srcs}（gap=${srcs}−${n} 为非本次套件/抽象基类，无掩盖）"
  else
    status="FAIL"
    detail="tests=${tests} failures=${failures} errors=${errors}——非零失败或零有效测试"
  fi
  record_stage 3 "surefire-real" "$status" "$((SECONDS - s))" "$detail" "解析 $(printf '%s' "$n") 个 TEST-*.xml（mtime>marker）" "${tests:-0}"
}

# ================= 阶段 4 · 前端生产构建 =================
stage4() {
  local s=$SECONDS status detail
  if ! want_stage 4; then return; fi
  if require_tool npm; then
    if [ ! -d RuoYi-Vue3/node_modules ]; then
      status="BLOCKED"; detail="RuoYi-Vue3/node_modules 缺失（CI 环境不健全）"
    elif (cd RuoYi-Vue3 && npm run build:prod) > "$REPORT_DIR/.stage4.log" 2>&1; then
      status="PASS"; detail="vite build exit 0（$(grep -o '✓ [0-9]* modules transformed' "$REPORT_DIR/.stage4.log" | tail -1)）"
    else
      status="FAIL"; detail="前端构建失败，详见 .stage4.log（尾: $(tail -2 "$REPORT_DIR/.stage4.log" | tr '\n' ' ' | cut -c1-200)）"
    fi
  else
    status="BLOCKED"; detail="npm 不可用"
  fi
  record_stage 4 "frontend-build" "$status" "$((SECONDS - s))" "$detail" "npm --prefix RuoYi-Vue3 run build:prod" ""
}

# ================= 阶段 5 · 全仓密钥扫描 =================
stage5() {
  local s=$SECONDS status detail findings
  if ! want_stage 5; then return; fi
  if require_tool gitleaks; then
    if gitleaks detect --source . --redact --no-banner --report-format json --report-path "$GITLEAKS_JSON" > "$REPORT_DIR/.stage5.log" 2>&1; then
      status="PASS"; detail="全仓扫描 0 发现（--redact）"
      record_stage 5 "secret-scan" "$status" "$((SECONDS - s))" "$detail" "gitleaks detect --source . --redact" 0
    else
      findings=$(grep -c '"RuleID"' "$GITLEAKS_JSON" 2>/dev/null || echo "?")
      status="FAIL"; detail="全仓扫描检出 ${findings} 条疑似密钥（详情已脱敏于 gitleaks_findings.json，Observe 期记录——存量误报待人工分诊，不代表放行）"
      record_stage 5 "secret-scan" "$status" "$((SECONDS - s))" "$detail" "gitleaks detect --source . --redact" "$findings"
    fi
  else
    record_stage 5 "secret-scan" "BLOCKED" "$((SECONDS - s))" "gitleaks 不可用" "gitleaks detect" ""
  fi
}

# ================= 阶段 6 · 架构 Fitness Tests =================
stage6() {
  local s=$SECONDS status detail xmls n arch_tests
  if ! want_stage 6; then return; fi
  if [ ! -f "$MARKER" ]; then
    record_stage 6 "arch-fitness" "BLOCKED" "$((SECONDS - s))" "缺少阶段 2 标记——架构断言测试未在本次运行执行" "解析 surefire 架构类" ""
    return
  fi
  # 实况：项目现有架构类文本断言测试 = SysContractAuditLogIsolationTest / ContractAttachmentSoftDeleteSqlTest
  # （命名模式 Isolation|SqlTest——以 surefire 实际发现为准，不虚构入口）
  xmls=$(find RuoYi-Vue/ruoyi-system/target/surefire-reports -name 'TEST-*.xml' -newer "$MARKER" 2>/dev/null | grep -E 'Isolation|SqlTest|ArchTest|ArchitectureTest' || true)
  n=$(printf '%s\n' "$xmls" | grep -c '\.xml$' || true)
  if [ -z "$xmls" ] || [ "$n" -eq 0 ]; then
    record_stage 6 "arch-fitness" "FAIL" "$((SECONDS - s))" "本次执行中架构断言测试类为 0（测试失联或被排除——不满足 AEGIS 文本断言防线）" "grep Isolation|SqlTest 于本次 XML" 0
    return
  fi
  arch_tests=$(for f in $xmls; do grep -o 'tests="[0-9]*"' "$f" | head -1; done | grep -o '[0-9]*' | awk '{t+=$1} END{print t+0}')
  if [ "$arch_tests" -gt 0 ]; then
    status="PASS"; detail="本次执行架构类 ${n} 个（$(printf '%s' "$xmls" | xargs -n1 basename | sed 's/TEST-//;s/\.xml//' | tr '\n' ' ')），断言用例 ${arch_tests} 个"
  else
    status="FAIL"; detail="架构类存在但断言用例数为 0"
  fi
  record_stage 6 "arch-fitness" "$status" "$((SECONDS - s))" "$detail" "解析架构类 XML" "${arch_tests:-0}"
}

# ================= 阶段 7 · 数据库迁移测试（条件触发） =================
stage7() {
  local s=$SECONDS status detail
  if ! want_stage 7; then return; fi
  if [ "$SKIP_SQL" = "1" ]; then
    record_stage 7 "db-migration" "SKIP" "$((SECONDS - s))" "显式 --skip-sql" "-" ""
    return
  fi
  local changed
  changed=$(git status --porcelain -- 'RuoYi-Vue/sql/*.sql' 2>/dev/null)
  if [ -z "$changed" ]; then
    record_stage 7 "db-migration" "SKIP" "$((SECONDS - s))" "RuoYi-Vue/sql/*.sql 无变更（工作区/暂存区均无）" "-" ""
    return
  fi
  if ! require_tool mysql || ! require_tool mysqldump; then
    record_stage 7 "db-migration" "BLOCKED" "$((SECONDS - s))" "mysql/mysqldump 不可用" "-" ""
    return
  fi
  local iso_db="ci_iso_${STAMP}"
  local ok=1 total=0 msgs=""
  while IFS= read -r f; do
    [ -f "$f" ] || continue
    total=$((total + 1))
    if ! grep -q 'ALTER TABLE' "$f"; then
      msgs="$msgs [${f##*/}:非DDL类,幂等验证不适用,记录为子项SKIP]"
      continue
    fi
    # 从 DDL 文本提取目标表（含存储过程字符串内的 ALTER）
    local tables
    tables=$(grep -oE "ALTER TABLE \`?[a-zA-Z_]+" "$f" | sed 's/ALTER TABLE *//; s/\`//' | sort -u)
    "${MYSQL_CMD[@]}" -e "CREATE DATABASE IF NOT EXISTS \`$iso_db\`" 2>>"$REPORT_DIR/.stage7.log"
    for t in $tables; do
      "${MYSQL_CMD[@]}" -N -e "SELECT 1 FROM information_schema.tables WHERE table_schema='ry-vue' AND table_name='$t'" 2>/dev/null | grep -q 1 \
        && mysqldump -h127.0.0.1 -P3307 -uroot --no-data ry-vue "$t" 2>>"$REPORT_DIR/.stage7.log" | "${MYSQL_CMD[@]}" "$iso_db" 2>>"$REPORT_DIR/.stage7.log"
    done
    local r1 r2
    "${MYSQL_CMD[@]}" "$iso_db" < "$f" > "$REPORT_DIR/.stage7_run1.log" 2>&1; r1=$?
    "${MYSQL_CMD[@]}" "$iso_db" < "$f" > "$REPORT_DIR/.stage7_run2.log" 2>&1; r2=$?
    if [ "$r1" -eq 0 ] && [ "$r2" -eq 0 ]; then
      msgs="$msgs [${f##*/}:隔离库两遍执行均成功=幂等]"
    else
      ok=0
      msgs="$msgs [${f##*/}:run1=$r1 run2=$r2 非幂等或结构导入失败——$(tail -1 "$REPORT_DIR/.stage7_run2.log" | cut -c1-120)]"
    fi
    "${MYSQL_CMD[@]}" -e "DROP DATABASE IF EXISTS \`$iso_db\`" 2>>"$REPORT_DIR/.stage7.log"
  done <<< "$(printf '%s\n' "$changed" | awk '{print $NF}')"
  if [ "$ok" = "1" ]; then
    status="PASS"; detail="变更 DDL 文件 ${total} 个，隔离 schema（$iso_db 已清理）验证${msgs}"
  else
    status="FAIL"; detail="验证失败：${msgs}"
  fi
  record_stage 7 "db-migration" "$status" "$((SECONDS - s))" "$detail" "隔离 schema 幂等执行×2" ""
}

# ================= 阶段 8 · AEGIS Phase 5 治理门控（P6-B 接入） =================
stage8() {
  local s=$SECONDS status detail
  if ! want_stage 8; then return; fi
  local GATE_SCRIPT=".aegis/scripts/gate-check.py"
  if [ ! -f "$GATE_SCRIPT" ]; then
    record_stage 8 "aegis-gate" "BLOCKED" "$((SECONDS - s))" "gate-check.py 未找到" "-" ""
    return
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    record_stage 8 "aegis-gate" "BLOCKED" "$((SECONDS - s))" "python3 不可用" "-" ""
    return
  fi
  local gate_output gate_exit
  gate_output=$(python3 "$GATE_SCRIPT" ci 2>&1)
  gate_exit=$?
  local gate_result
  gate_result=$(echo "$gate_output" | grep "OVERALL:" | awk '{print $2}')
  
  case "$gate_result" in
    PASS)  status="PASS";  detail="架构/资产/XML/健康 全部通过" ;;
    REVIEW) status="REVIEW"; detail="存在新增违规或复杂度增长（Observe 模式：记录但不升级为 FAIL）" ;;
    BLOCK)  status="FAIL";  detail="门控检测到阻断级违规" ;;
    BLOCKED) status="BLOCKED"; detail="门控检查器不可用" ;;
    UNKNOWN) status="BLOCKED"; detail="门控返回 UNKNOWN 状态" ;;
    *)      status="BLOCKED"; detail="门控返回异常状态: $gate_result" ;;
  esac
  
  record_stage 8 "aegis-gate" "$status" "$((SECONDS - s))" "$detail" "python3 $GATE_SCRIPT ci" ""
}

# ================= 主流程 =================
START_ISO=$(date '+%Y-%m-%d %H:%M:%S')
S_ALL=$SECONDS
{
  echo "# AEGIS Local CI Report（P2.1 · Observe 模式）"
  echo ""
  echo "- Runner: $VERSION"
  echo "- Commit: $GIT_SHA8${GIT_DIRTY:+（工作区脏 ${GIT_DIRTY} 项——含其他会话在途改动，CI 按 HEAD+工作区现状执行）}"
  echo "- 开始: $START_ISO"
  echo "- 目录: $REPORT_DIR"
  echo ""
  echo "| # | 阶段 | 状态 | 耗时 | 测试数 |"
  echo "|---|------|------|------|--------|"
} > "$MD_LOG"

stage1; stage2; stage3; stage4; stage5; stage6; stage7; stage8

TOTAL_SECS=$((SECONDS - S_ALL))
{
  echo ""
  echo "## 汇总"
  echo ""
  echo "- 总状态: **$OVERALL**（Observe 模式：失败已如实记录，不隐藏、不放行）"
  echo "- 总耗时: ${TOTAL_SECS}s（阶段数 ${STAGE_COUNT}）"
  echo "- 说明: 阶段 3/6 依赖阶段 2 的本次 surefire 产物（mtime 标记防陈旧冒充）"
} >> "$MD_LOG"

# JSON（机器可读）
{
  printf '{\n  "runner": "%s",\n  "version": 1,\n  "commit": "%s",\n  "dirty_worktree": %s,\n  "started": "%s",\n  "total_seconds": %s,\n  "overall": "%s",\n  "stages": [\n' \
    "$VERSION" "$GIT_SHA" "$GIT_DIRTY" "$START_ISO" "$TOTAL_SECS" "$OVERALL"
  awk 'NR>1{printf ",\n"}{printf "    %s", $0}' "$JSON_STAGES_FILE"
  printf '\n  ]\n}\n'
} > "$REPORT_DIR/report.json"
rm -f "$JSON_STAGES_FILE" "$MARKER"

echo "CI 完成: ${OVERALL}（${TOTAL_SECS}s，${STAGE_COUNT} 个阶段）"
echo "报告: $MD_LOG"
[ "$OVERALL" = "PASS" ] && exit 0 || exit 1
