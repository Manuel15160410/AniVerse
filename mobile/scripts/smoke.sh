#!/usr/bin/env bash
# Instala el APK en el emulador y lo conecta al motor real de este equipo.
set -euo pipefail
apk=$1
out=$(dirname "$apk")
code=ABCDE-23456
data=$(mktemp -d)

# Por 10.0.2.2 el motor vería 127.0.0.1 y lo trataría como local; con la IP de
# la máquina cuenta como otro equipo de la red, igual que un teléfono.
ip=$(hostname -I | awk '{print $1}')
(cd backend && ANIVERSE_DATA_DIR=$data ANIVERSE_HOST=0.0.0.0 ANIVERSE_LAN_TOKEN=$code python run.py) > "$data/motor.log" 2>&1 &
engine=$!
trap 'kill $engine 2>/dev/null || true; tail -40 "$data/motor.log"' EXIT
for _ in $(seq 60); do curl -fs "http://$ip:8791/api/health" && break; sleep 1; done

screen() { adb exec-out screencap -p > "$out/$1.png"; }
ui() { adb shell uiautomator dump /sdcard/ui.xml > /dev/null 2>&1 && adb shell cat /sdcard/ui.xml; }
wait_for() {
  for _ in $(seq 40); do ui | grep -q "$1" && return 0; sleep 1; done
  screen fallo; ui | head -c 4000; echo "No apareció: $1"; return 1
}
tap() { # centro del primer elemento con ese texto
  read -r x y < <(ui | grep -o "<node[^>]*text=\"$1\"[^>]*>" | head -1 |
    sed -E 's/.*bounds="\[([0-9]+),([0-9]+)\]\[([0-9]+),([0-9]+)\]".*/\1 \2 \3 \4/' | awk '{print int(($1+$3)/2), int(($2+$4)/2)}')
  adb shell input tap "$x" "$y"
}

adb install "$apk"
adb logcat -c
adb shell am start -W -n app.aniverse.shorts/.MainActivity
wait_for "Conecta con tu PC"
screen 1-conectar
tap "Dirección (192.168.1.20:8791)"; adb shell input text "$ip:8791"; adb shell input keyevent KEYCODE_BACK; sleep 1
tap "Código (ABCDE-12345)"; adb shell input text "$code"; adb shell input keyevent KEYCODE_BACK; sleep 1
tap "CONECTAR" 2>/dev/null || tap "Conectar"
wait_for "Aún no hay Shorts"
screen 2-conectado
if adb logcat -d | grep -A20 "FATAL EXCEPTION" | grep -q app.aniverse; then adb logcat -d | grep -A30 "FATAL EXCEPTION"; exit 1; fi
echo "ANDROID_SMOKE_OK"
