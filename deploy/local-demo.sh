#!/bin/sh
# Crea en el entorno local una cuenta con los datos de ejemplo ya cargados y
# enseña cómo entrar. Después de sh deploy/local-up.sh:
#
#   sh deploy/local-demo.sh                             # demo@example.com, electricista
#   sh deploy/local-demo.sh otra@example.com albanil    # otro email, otro oficio
#
# - El registro está cerrado (RN-13) y en local no se envía ningún email, así
#   que la cuenta es de cortesía, ya verificada: la crea kapataz-admin en
#   kapataz-operator (ADR-031).
# - La contraseña es aleatoria y se enseña una sola vez, aquí: con --https, la
#   app se ve desde la red local.
# - Los datos los carga la propia API, como «Probar con datos de ejemplo»
#   (backend/src/kapataz/local_demo.py). Todos son inventados (ADR-020).

set -eu

KAPATAZ_ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
# shellcheck source=deploy/lib.sh
. "$KAPATAZ_ROOT/deploy/lib.sh"

main() {
    [ "$#" -le 2 ] || kapataz_die "uso: sh deploy/local-demo.sh [email] [electricista|albanil]"
    email=${1:-demo@example.com}
    trade=${2:-electricista}
    case $trade in
        electricista | albanil) ;;
        *) kapataz_die "«$trade» no tiene datos de ejemplo: electricista o albanil" ;;
    esac

    kapataz_require docker
    [ -r "$KAPATAZ_LOCAL_ENV_FILE" ] \
        || kapataz_die "falta $KAPATAZ_LOCAL_ENV_FILE: arranca antes con sh deploy/local-up.sh"
    [ -n "$(kapataz_local_compose ps --status running --quiet kapataz)" ] \
        || kapataz_die "la app no está en marcha: arranca antes con sh deploy/local-up.sh"

    # Antes de crear nada: en producción, el proyecto de Compose se llama igual.
    [ "$(kapataz_local_compose exec -T kapataz printenv APP_ENV)" = local ] \
        || kapataz_die "solo se usa en el entorno local (APP_ENV=local)"

    password=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
    kapataz_log "creando la cuenta $email"
    printf '%s\n' "$password" \
        | kapataz_local_compose --profile tools run --rm --no-deps --no-TTY kapataz-operator \
            kapataz-admin create-user --email "$email" >/dev/null \
        || kapataz_die "no se ha creado la cuenta. Si ya existe, usa otro email: sh deploy/local-demo.sh otra@example.com"

    # Antes de cargar: si la carga falla, la cuenta ya sirve.
    printf '\n  Email:       %s\n  Contraseña:  %s\n\n' "$email" "$password"

    kapataz_log "cargando los datos de ejemplo ($trade)"
    printf '%s\n%s\n%s\n' "$email" "$password" "$trade" \
        | kapataz_local_compose exec -T kapataz python -m kapataz.local_demo \
        || kapataz_die "la cuenta está creada, pero no se ha confirmado la carga: entra y, si no hay datos, pulsa «Probar con datos de ejemplo»"
    kapataz_log "listo: entra con esa cuenta y, en «Cuenta» («Más» en el móvil), pulsa «Demostración»"
}

main "$@"
