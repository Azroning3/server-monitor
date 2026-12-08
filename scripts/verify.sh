#!/usr/bin/env bash
# Проверка стека на сервере. Запуск из каталога проекта:  sudo ./scripts/verify.sh
# Трогает только сам стек мониторинга и собственный тестовый контейнер mon-selftest.
set -euo pipefail
cd "$(dirname "$0")/.."

DOCKER=${DOCKER:-docker}
TEST=mon-selftest
envv() { local v; v=$(grep -E "^$1=" .env 2>/dev/null | tail -n1 | cut -d= -f2-); echo "${v:-$2}"; }
PROM="http://127.0.0.1:$(envv PROMETHEUS_PORT 9090)"
G_ADDR=$(envv GRAFANA_BIND_ADDR 127.0.0.1); G_PORT=$(envv GRAFANA_PORT 3000)
G_USER=$(envv GRAFANA_ADMIN_USER admin); G_PASS=$(envv GRAFANA_ADMIN_PASSWORD "")
INTERVAL=$(envv SCRAPE_INTERVAL 30s)

ok()   { printf '\033[32m[ OK ]\033[0m %s\n' "$1"; }
fail() { printf '\033[31m[FAIL]\033[0m %s\n' "$1"; FAILED=1; }
step() { printf '\n== %s\n' "$1"; }
FAILED=0

pq() { curl -fsS --max-time 10 --data-urlencode "query=$1" "$PROM/api/v1/query"; }
has_result() { pq "$1" | grep -q '"result":\[{'; }
wait_for() { # wait_for <секунд> <команда...>
  local limit=$1; shift
  for ((i = 0; i < limit; i += 5)); do "$@" && return 0; sleep 5; done; return 1
}
bot() { $DOCKER compose exec -T "${BOT_ENV[@]}" bot python -m app.cli "$@"; }
BOT_ENV=()
grafana() { printf 'user = "%s:%s"\n' "$G_USER" "$G_PASS" | curl -fsS --max-time 10 -K - "http://$G_ADDR:$G_PORT$1"; }
cleanup() {
  $DOCKER rm -f "$TEST" >/dev/null 2>&1 || true
  $DOCKER compose start cadvisor >/dev/null 2>&1 || true
}
trap cleanup EXIT

step "0. Стек запущен, наружу ничего не слушает"
wait_for 60 curl -fsS --max-time 5 -o /dev/null "$PROM/-/ready" && ok "Prometheus готов ($PROM)" || { fail "Prometheus не отвечает"; exit 1; }
for job in node cadvisor prometheus; do
  wait_for 90 has_result "up{job=\"$job\"} == 1" && ok "источник $job доступен" || fail "источник $job недоступен"
done
ports="$(envv PROMETHEUS_PORT 9090)|$(envv NODE_EXPORTER_PORT 9100)|$(envv CADVISOR_PORT 8081)|$G_PORT"
open=$(ss -tlnH | awk '{print $4}' | grep -E ":($ports)\$" | grep -v -E "^(127\.0\.0\.1|$G_ADDR):" || true)
[ -z "$open" ] && ok "порты мониторинга слушают только 127.0.0.1 / $G_ADDR" || fail "порты открыты шире, чем нужно: $open"

step "1. Тестовый контейнер появляется автоматически"
$DOCKER rm -f "$TEST" >/dev/null 2>&1 || true
$DOCKER run -d --name "$TEST" --cpus 0.3 --memory 64m --label purpose=monitoring-selftest \
  busybox:1.36 sh -c 'while :; do :; done' >/dev/null
echo "контейнер $TEST запущен, ждём сбор метрик (интервал $INTERVAL)…"
wait_for 180 has_result "container_last_seen{name=\"$TEST\"}" \
  && ok "Prometheus: $TEST найден без изменения конфигурации" || fail "Prometheus: $TEST не появился за 180 с"

if [ -n "$G_PASS" ]; then
  # Тот же запрос выполняет переменная «Контейнер» на дашборде Docker Containers Overview.
  wait_for 60 sh -c "printf 'user = \"%s:%s\"\n' '$G_USER' '$G_PASS' | curl -fsS --max-time 10 -K - \
    'http://$G_ADDR:$G_PORT/api/datasources/proxy/uid/prometheus/api/v1/label/name/values' | grep -q '\"$TEST\"'" \
    && ok "Grafana: $TEST есть в списке переменной «Контейнер»" || fail "Grafana: $TEST не найден через источник данных"
  for uid in linux-host docker-containers; do
    grafana "/api/dashboards/uid/$uid" >/dev/null && ok "Grafana: дашборд $uid загружен из файлов" || fail "Grafana: дашборда $uid нет"
  done
else
  fail "GRAFANA_ADMIN_PASSWORD не задан в .env — проверка Grafana пропущена"
fi

if wait_for 300 sh -c "$DOCKER compose exec -T bot python -m app.cli containers | grep -q '$TEST — [0-9]'"; then
  ok "бот: $TEST есть в ответе /containers"
else
  fail "бот: $TEST не попал в ответ /containers"
fi
bot containers
bot container "$TEST"

step "2. Остановка сборщика: бот сообщает о недоступности источника"
$DOCKER compose stop cadvisor >/dev/null
wait_for 120 has_result 'up{job="cadvisor"} == 0' && ok "Prometheus видит, что cAdvisor не отвечает" || fail "up{job=cadvisor} не стал 0"
out=$(bot containers)
echo "$out"
echo "$out" | grep -q "источник данных недоступен" && ok "/containers: «источник данных недоступен»" || fail "/containers не сообщил о недоступности"
echo "$out" | grep -qi "контейнеры остановлены\." && ok "/containers не называет это остановкой контейнеров" || fail "нет оговорки про остановку"
bot status | grep -q "cAdvisor (контейнеры): ❌ недоступен" && ok "/status: cAdvisor недоступен" || fail "/status не показал недоступный cAdvisor"
$DOCKER compose start cadvisor >/dev/null
wait_for 120 has_result 'up{job="cadvisor"} == 1' && ok "cAdvisor снова доступен" || fail "cAdvisor не вернулся"

step "3. /analyze без ключа LLM"
BOT_ENV=(-e ANTHROPIC_API_KEY=)
out=$(bot analyze 15m)
echo "$out"
echo "$out" | grep -q "отчёт по доступным фактам" && ok "/analyze вернул отчёт по фактам без модели" || fail "/analyze без ключа не вернул отчёт"

step "Итог"
[ "$FAILED" = 0 ] && ok "все проверки пройдены" || { fail "есть непройденные проверки"; exit 1; }
