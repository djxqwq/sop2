#!/usr/bin/env bash
set -euo pipefail

MYSQL_HOST="${MYSQL_HOST:-127.0.0.1}"
MYSQL_PORT="${MYSQL_PORT:-3306}"
MYSQL_DATABASE="${MYSQL_DATABASE:-sop_detection}"
MYSQL_APP_USER="${MYSQL_APP_USER:-sop_app}"
MYSQL_APP_PASSWORD="${MYSQL_APP_PASSWORD:-sop_detection}"
MYSQL_ROOT_USER="${MYSQL_ROOT_USER:-root}"
MYSQL_ROOT_PASSWORD="${MYSQL_ROOT_PASSWORD:-}"
SKIP_INSTALL="${SKIP_INSTALL:-0}"
MYSQL_ROOT_MODE=""

log() {
  printf '[mysql-setup] %s\n' "$*"
}

has_command() {
  command -v "$1" >/dev/null 2>&1
}

run_with_sudo() {
  if [[ "$(id -u)" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}

install_mysql_macos() {
  if ! has_command brew; then
    log "Homebrew is required on macOS. Install it first: https://brew.sh/"
    exit 1
  fi

  if ! brew list mysql >/dev/null 2>&1; then
    log "Installing MySQL with Homebrew..."
    brew install mysql
  else
    log "MySQL is already installed by Homebrew."
  fi

  log "Starting MySQL service..."
  brew services start mysql >/dev/null
}

install_mysql_debian() {
  log "Installing MySQL with apt..."
  run_with_sudo apt-get update
  run_with_sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y mysql-server

  log "Starting MySQL service..."
  if has_command systemctl; then
    run_with_sudo systemctl enable --now mysql
  else
    run_with_sudo service mysql start
  fi
}

install_mysql_rhel() {
  local installer="$1"
  log "Installing MySQL with ${installer}..."
  run_with_sudo "$installer" install -y mysql-server

  log "Starting MySQL service..."
  if has_command systemctl; then
    run_with_sudo systemctl enable --now mysqld
  else
    run_with_sudo service mysqld start
  fi
}

install_mysql() {
  if [[ "$SKIP_INSTALL" == "1" ]]; then
    log "Skipping package installation because SKIP_INSTALL=1."
    return
  fi

  case "$(uname -s)" in
    Darwin)
      install_mysql_macos
      ;;
    Linux)
      if has_command apt-get; then
        install_mysql_debian
      elif has_command dnf; then
        install_mysql_rhel dnf
      elif has_command yum; then
        install_mysql_rhel yum
      else
        log "Unsupported Linux package manager. Install MySQL manually, then rerun with SKIP_INSTALL=1."
        exit 1
      fi
      ;;
    *)
      log "Unsupported OS. Install MySQL manually, then rerun with SKIP_INSTALL=1."
      exit 1
      ;;
  esac
}

mysql_root() {
  case "$MYSQL_ROOT_MODE" in
    password)
      mysql -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_ROOT_USER" "-p${MYSQL_ROOT_PASSWORD}" "$@"
      ;;
    passwordless)
      mysql -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_ROOT_USER" "$@"
      ;;
    passwordless_socket)
      mysql -u "$MYSQL_ROOT_USER" "$@"
      ;;
    sudo)
      run_with_sudo mysql "$@"
      ;;
    *)
      log "Internal error: MySQL root connection mode was not detected."
      exit 1
      ;;
  esac
}

detect_mysql_root_mode() {
  if [[ -n "$MYSQL_ROOT_PASSWORD" ]]; then
    MYSQL_ROOT_MODE="password"
    mysql_root -e "SELECT 1" >/dev/null
    return
  fi

  if mysql -u "$MYSQL_ROOT_USER" -e "SELECT 1" >/dev/null 2>&1; then
    MYSQL_ROOT_MODE="passwordless_socket"
    return
  fi

  if mysql -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_ROOT_USER" -e "SELECT 1" >/dev/null 2>&1; then
    MYSQL_ROOT_MODE="passwordless"
    return
  fi

  if has_command sudo && run_with_sudo mysql -e "SELECT 1" >/dev/null 2>&1; then
    MYSQL_ROOT_MODE="sudo"
    return
  fi

  log "Could not connect as root. Set MYSQL_ROOT_PASSWORD and rerun."
  exit 1
}

sql_escape_string() {
  printf "%s" "$1" | sed "s/'/''/g"
}

sql_escape_identifier() {
  printf "%s" "$1" | sed 's/`/``/g'
}

configure_database() {
  local db_name
  local app_user
  local app_password
  db_name="$(sql_escape_identifier "$MYSQL_DATABASE")"
  app_user="$(sql_escape_string "$MYSQL_APP_USER")"
  app_password="$(sql_escape_string "$MYSQL_APP_PASSWORD")"

  log "Creating database '${MYSQL_DATABASE}' if needed..."
  mysql_root <<SQL
CREATE DATABASE IF NOT EXISTS \`${db_name}\`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;
SQL

  if [[ "$MYSQL_APP_USER" != "root" ]]; then
    log "Creating application user '${MYSQL_APP_USER}' if needed..."
    mysql_root <<SQL
CREATE USER IF NOT EXISTS '${app_user}'@'%' IDENTIFIED BY '${app_password}';
CREATE USER IF NOT EXISTS '${app_user}'@'localhost' IDENTIFIED BY '${app_password}';
GRANT ALL PRIVILEGES ON \`${db_name}\`.* TO '${app_user}'@'%';
GRANT ALL PRIVILEGES ON \`${db_name}\`.* TO '${app_user}'@'localhost';
FLUSH PRIVILEGES;
SQL
  fi
}

print_summary() {
  cat <<EOF

MySQL setup complete.

Use this in config.local.yaml or config.server.yaml:

server:
  mysql:
    host: "${MYSQL_HOST}"
    port: ${MYSQL_PORT}
    user: "${MYSQL_APP_USER}"
    password: "${MYSQL_APP_PASSWORD}"
    database: "${MYSQL_DATABASE}"
    charset: "utf8mb4"
    time_zone: "+08:00"
EOF
}

install_mysql
detect_mysql_root_mode
configure_database
print_summary
