# pitun-naive — NaiveProxy sidecar image

Образ на базе Debian bookworm-slim с бинарником [NaiveProxy](https://github.com/klzgrad/naiveproxy).
Один контейнер — один настроенный naive-клиент. PiTun запускает отдельный
контейнер на каждую enabled ноду с `protocol=naive`.

## Архитектура

```
xray (host, spawned by backend)
   │   SOCKS5 → 127.0.0.1:<internal_port>
   ▼
pitun-naive-<node_id>  (network_mode: host, listen 127.0.0.1:<internal_port>)
   │   HTTPS/TLS 443
   ▼
naive-server (Caddy + forwardproxy) на VPS
```

Loopback-only bind гарантирует, что SOCKS не виден из LAN.

## Сборка

Собирается локально PiTun-деплой-скриптом:

```bash
docker build -t pitun-naive:latest ./docker/naive
```

Мульти-арх (amd64/arm64):

```bash
docker buildx build --platform linux/amd64,linux/arm64 \
    -t pitun-naive:latest ./docker/naive
```

## Обновление версии naive

При смене `NAIVE_VERSION` в `Dockerfile` обновите SHA-256 архивов для x64,
arm64 и arm из [официального релиза](https://github.com/klzgrad/naiveproxy/releases).
Сборка проверяет архив до распаковки и запускает `naive --version`. В выводе
может отсутствовать суффикс релиза, поэтому сравнивайте также контрольные суммы.

После смены версии нужно пересоздать все активные sidecar-контейнеры
(в PiTun — через кнопку «Restart sidecar» на странице Nodes).

## Конфиг

`config.json` монтируется в `/etc/naive/config.json`. Пример:

```json
{
  "listen": "socks://127.0.0.1:20800",
  "proxy": "https://user:pass@your-domain.com",
  "padding": true
}
```

PiTun формирует и кладёт его в `/etc/pitun/naive/<node_id>.json` на хосте,
а контейнер запускается с `-v /etc/pitun/naive/<id>.json:/etc/naive/config.json:ro`.
