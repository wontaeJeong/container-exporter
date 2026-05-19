# Docker Container State Exporter

## 1. 실행 방법

```bash
docker compose up -d --build
curl -fsS http://localhost:9487/healthz
curl -fsS http://localhost:9487/metrics | grep docker_container_running
```

## 2. Prometheus scrape config

```yaml
scrape_configs:
  - job_name: docker-container-state-exporter
    scrape_interval: 15s
    static_configs:
      - targets:
          - "<docker-host>:9487"
```

## 3. alert rule 적용 방법

`prometheus-alerts.yml`을 Prometheus rule file로 추가한다.

```yaml
rule_files:
  - /etc/prometheus/rules/docker-container-state.yml
```

Prometheus reload endpoint가 켜져 있으면 reload한다.

```bash
curl -X POST http://<prometheus-host>:9090/-/reload
```

## 4. stopped container 테스트 방법

```bash
docker run -d --name exporter-test nginx:alpine
docker stop exporter-test
curl -s http://localhost:9487/metrics | grep 'name="exporter-test"'
docker rm exporter-test
```

기대값:

```text
docker_container_running{...,name="exporter-test",...} 0
docker_container_state{...,name="exporter-test",state="exited",...} 1
```

## 5. Docker socket 보안 주의

`/var/run/docker.sock`을 마운트한 exporter는 Docker host에 강한 권한을 가진다. Exporter endpoint를 public internet에 노출하지 않는다.
