#!/bin/bash
# BotEPU deployment script
# Usage: ./deploy.sh [build|start|stop|restart|logs|status]
# Default: build + start

set -e

COMPOSE_FILE="docker-compose.yml"
SERVICE="bot"
CONTAINER="botepu"

# Colors
GREEN='\033[0;32m'
RED='\033[0;31m'
NC='\033[0m'

log() { echo -e "${GREEN}[BotEPU]${NC} $1"; }
err() { echo -e "${RED}[BotEPU]${NC} $1"; }

# Check .env exists
check_env() {
    if [ ! -f .env ]; then
        err ".env file not found!"
        echo "Copy .env.example to .env and fill in your values:"
        echo "  cp .env.example .env"
        exit 1
    fi
}

cmd_build() {
    log "Building Docker image..."
    docker compose -f "$COMPOSE_FILE" build
}

cmd_start() {
    check_env
    log "Starting BotEPU..."
    docker compose -f "$COMPOSE_FILE" up -d
    log "Bot started! Use './deploy.sh logs' to view output."
}

cmd_stop() {
    log "Stopping BotEPU..."
    docker compose -f "$COMPOSE_FILE" down
    log "Bot stopped."
}

cmd_restart() {
    log "Restarting BotEPU..."
    docker compose -f "$COMPOSE_FILE" restart
    log "Bot restarted."
}

cmd_logs() {
    docker compose -f "$COMPOSE_FILE" logs -f --tail=50
}

cmd_status() {
    docker compose -f "$COMPOSE_FILE" ps
    echo ""
    # Health check
    if docker inspect --format='{{.State.Health.Status}}' "$CONTAINER" 2>/dev/null; then
        log "Container health: $(docker inspect --format='{{.State.Health.Status}}' $CONTAINER)"
    fi
}

cmd_update() {
    log "Updating BotEPU..."
    git pull
    cmd_build
    docker compose -f "$COMPOSE_FILE" up -d
    log "Update complete!"
}

# Main
case "${1:-deploy}" in
    build)   cmd_build ;;
    start)   cmd_start ;;
    stop)    cmd_stop ;;
    restart) cmd_restart ;;
    logs)    cmd_logs ;;
    status)  cmd_status ;;
    update)  cmd_update ;;
    deploy)
        check_env
        cmd_build
        cmd_start
        ;;
    *)
        echo "Usage: $0 [build|start|stop|restart|logs|status|update|deploy]"
        echo ""
        echo "  deploy   - Build + start (default)"
        echo "  build    - Build Docker image"
        echo "  start    - Start bot"
        echo "  stop     - Stop bot"
        echo "  restart  - Restart bot"
        echo "  logs     - View logs (follow)"
        echo "  status   - Show container status"
        echo "  update   - Git pull + rebuild + restart"
        exit 1
        ;;
esac
