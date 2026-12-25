#!/bin/sh
# Bootables showcase helper, run as root in the VM. The screenshot script on
# the host asks over a virtio port to open one kind of app in the demo
# account's session ("open files"), and later to close it ("close files").
# Each request gets one line back.
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/run/current-system/sw/bin
port=/dev/virtio-ports/org.bootables.show
i=0
while [ ! -e "$port" ] && [ $i -lt 120 ]; do sleep 1; i=$((i + 1)); done
[ -e "$port" ] || exit 0
U=demo
H=/home/$U
DIRS="/usr/share/applications /usr/local/share/applications /var/lib/flatpak/exports/share/applications $H/.local/share/flatpak/exports/share/applications /run/current-system/sw/share/applications /etc/profiles/per-user/$U/share/applications"

# The environment of a process in the demo account's graphical session:
# the shell, panel or compositor when one is running, since helper
# processes (Flatpak's bus proxy, say) can carry a different one.
SESSION_PROCS="gnome-shell plasmashell kwin_wayland cosmic-panel cosmic-comp xfce4-panel xfce4-session xfwl4 niri sway Hyprland labwc wayfire gala budgie-panel mate-panel cinnamon lxqt-panel pantheon-panel qtile river dwl miracle-wm"
session_env() {
  UID_DEMO=$(id -u "$U" 2>/dev/null) || return 1
  for pass in session other; do
    for d in /proc/[0-9]*; do
      [ "$(stat -c %u "$d" 2>/dev/null)" = "$UID_DEMO" ] || continue
      comm=$(cat "$d/comm" 2>/dev/null) || continue
      case " $SESSION_PROCS " in *" $comm "*) known=yes;; *) known=no;; esac
      if [ $pass = session ]; then [ $known = yes ] || continue
      else case $comm in bwrap|xdg-dbus-proxy|flatpak*) continue;; esac; fi
      if env_of "$d"; then return 0; fi
    done
  done
  # A compositor's own environment can lack its display, which it sets for
  # its children. Take the display from the socket it made.
  run=/run/user/$UID_DEMO
  sock=$(ls "$run" 2>/dev/null | grep -E '^wayland-[0-9]+$' | head -n 1)
  [ -n "$sock" ] || return 1
  for d in /proc/[0-9]*; do
    [ "$(stat -c %u "$d" 2>/dev/null)" = "$UID_DEMO" ] || continue
    comm=$(cat "$d/comm" 2>/dev/null) || continue
    case " $SESSION_PROCS " in *" $comm "*) ;; *) continue;; esac
    echo "session environment from $comm, with $sock" >&2
    { tr '\0' '\n' < "$d/environ" 2>/dev/null | grep -E '^(XAUTHORITY|XDG_CURRENT_DESKTOP|XDG_SESSION_TYPE|XDG_SESSION_DESKTOP|XDG_DATA_DIRS|DESKTOP_SESSION|PATH)=' | grep -v ' '
      echo "WAYLAND_DISPLAY=$sock"; echo "XDG_RUNTIME_DIR=$run"
      [ -S "$run/bus" ] && echo "DBUS_SESSION_BUS_ADDRESS=unix:path=$run/bus"; }
    return 0
  done
  return 1
}

env_of() {
  e=$(tr '\0' '\n' < "$1/environ" 2>/dev/null) || return 1
  printf '%s\n' "$e" | grep -qE '^(WAYLAND_DISPLAY|DISPLAY)=' || return 1
  if ! printf '%s\n' "$e" | grep -q '^DBUS_SESSION_BUS_ADDRESS='; then
    # Sessions started by systemd keep the bus at its usual place.
    bus=$(printf '%s\n' "$e" | sed -n 's/^XDG_RUNTIME_DIR=//p' | head -n 1)
    [ -n "$bus" ] && [ -S "$bus/bus" ] || return 1
    e="$e
DBUS_SESSION_BUS_ADDRESS=unix:path=$bus/bus"
  fi
  echo "session environment from $(cat "$1/comm")" >&2
  printf '%s\n' "$e" | grep -E '^(WAYLAND_DISPLAY|DISPLAY|XAUTHORITY|DBUS_SESSION_BUS_ADDRESS|XDG_RUNTIME_DIR|XDG_CURRENT_DESKTOP|XDG_SESSION_TYPE|XDG_SESSION_DESKTOP|XDG_DATA_DIRS|DESKTOP_SESSION|PATH)=' | grep -v ' '
}

usable() { grep -q '^Exec=' "$1" && ! grep -qE '^(NoDisplay|Hidden)=true' "$1"; }

find_app() {
  case $1 in
    files) want=FileManager
      prefer="org.gnome.Nautilus org.kde.dolphin com.system76.CosmicFiles io.elementary.files thunar Thunar org.xfce.thunar nemo pcmanfm-qt";;
    software) want=PackageManager
      prefer="io.github.kolunmi.Bazaar org.gnome.Software org.kde.discover com.system76.CosmicStore io.elementary.appcenter";;
    settings) want=DesktopSettings
      prefer="org.gnome.Settings gnome-control-center systemsettings org.kde.systemsettings com.system76.CosmicSettings io.elementary.settings xfce-settings-manager org.xfce.settings.manager";;
    terminal) want=TerminalEmulator
      prefer="org.gnome.Ptyxis org.gnome.Console org.gnome.Terminal org.kde.konsole com.system76.CosmicTerm xfce4-terminal org.xfce.terminal io.elementary.terminal Alacritty foot kitty com.mitchellh.ghostty";;
    *) return 1;;
  esac
  for id in $prefer; do
    for d in $DIRS; do
      if [ -f "$d/$id.desktop" ] && usable "$d/$id.desktop"; then echo "$d/$id.desktop"; return 0; fi
    done
  done
  # Many panel and applet dialogs also say DesktopSettings, so settings
  # comes only from the known list.
  [ "$1" = settings ] && return 1
  for d in $DIRS; do
    for f in "$d"/*.desktop; do
      [ -f "$f" ] || continue
      if grep -q "^Categories=.*$want" "$f" && usable "$f"; then echo "$f"; return 0; fi
    done
  done
  return 1
}

as_user() {
  if command -v runuser >/dev/null 2>&1; then runuser -u "$U" -- "$@"
  elif command -v setpriv >/dev/null 2>&1; then setpriv --reuid="$UID_DEMO" --regid="$(id -g "$U")" --init-groups -- "$@"
  else su -s /bin/sh "$U" -c '"$0" "$@"' -- "$@"; fi
}

# The demo account's processes, to tell which ones opening an app started.
demo_pids() {
  for d in /proc/[0-9]*; do
    [ "$(stat -c %u "$d" 2>/dev/null)" = "$UID_DEMO" ] && echo "${d#/proc/}"
  done
}

# What to stop when closing: a Flatpak app id, or the program's name.
STOP=""
BEFORE=""
# A fresh system has its Flatpak remotes but not yet their catalogue, and
# an app store opened then shows an error. Fetch the catalogues as soon as
# the network is up, and open a store only once one is there.
appstream_ready() {
  for d in /var/lib/flatpak/appstream/*/*/active; do [ -e "$d" ] && return 0; done
  return 1
}

store_ready() {
  command -v flatpak >/dev/null 2>&1 || return 0
  if [ -z "$(flatpak remotes --system --columns=name 2>/dev/null)" ]; then
    # Discover only lists Flatpak apps here, so it would show an error.
    case $1 in *discover*) return 1;; esac
    return 0
  fi
  # Wait for the early fetch to finish too: a store that refreshes while
  # it runs falls back to an old copy and shows little.
  i=0
  while { ! appstream_ready || [ ! -e /run/bootables-appstream.done ]; } && [ $i -lt 16 ]; do
    sleep 5; i=$((i + 1))
  done
  appstream_ready
}

open_app() {
  f=$(find_app "$1") || { echo "none"; return; }
  if [ "$1" = software ] && ! store_ready "$f"; then
    echo "store not ready: no app catalogue" >&2
    echo "none"; return
  fi
  env_lines=$(session_env) || { echo "nosession"; return; }
  ex=$(sed -n 's/^Exec=//p' "$f" | head -n 1 | sed -E 's/ *%[fFuUdDnNickvm]//g')
  name=$(sed -n 's/^Name=//p' "$f" | head -n 1)
  # Settings opens on the page that shows the look, where the app takes one.
  if [ "$1" = settings ]; then
    case ${ex%% *} in
      *gnome-control-center)
        # Ubuntu's Settings keeps the look on its own page.
        if grep -q '^ID=ubuntu' /etc/os-release 2>/dev/null; then ex="${ex%% *} ubuntu"
        # GNOME's Appearance page is the panel named background.
        else ex="${ex%% *} background"; fi;;
      *cosmic-settings) ex="${ex%% *} appearance";;
      *systemsettings) ex="${ex%% *} kcm_lookandfeel";;
    esac
  fi
  case $ex in
    *flatpak\ run*) STOP="flatpak:$(printf '%s\n' "$ex" | awk '{print $NF}')";;
    *) prog=${ex%% *}; STOP="prog:${prog##*/}";;
  esac
  BEFORE=" $(demo_pids | tr '\n' ' ') "
  # GTK 4 apps try the GPU first and can show nothing on a plain virtual
  # screen, so they draw in software here.
  # SHELL too, or Konsole warns that it can't find one.
  vars="$(printf '%s\n' "$env_lines" | tr '\n' ' ') GSK_RENDERER=cairo LIBGL_ALWAYS_SOFTWARE=1"
  vars="$vars SHELL=$(getent passwd "$U" | cut -d: -f7)"
  echo "open $1: $ex" >&2
  # Start it as a process of the demo account. Without runuser or setpriv
  # (GNOME OS), start it as a unit of the account's own service manager.
  if command -v runuser >/dev/null 2>&1 || command -v setpriv >/dev/null 2>&1 || \
     ! command -v systemd-run >/dev/null 2>&1; then
    # shellcheck disable=SC2086
    (cd "$H" && as_user env $vars HOME="$H" USER="$U" LOGNAME="$U" \
       setsid sh -c "$ex" </dev/null >>/tmp/bootables-show.log 2>&1 3>&- &)
    echo "started directly" >&2
  else
    envargs=""
    for kv in $vars; do envargs="$envargs -E $kv"; done
    # shellcheck disable=SC2086
    timeout 20 systemd-run --machine="$U@.host" --user --collect --quiet $envargs -- sh -c "$ex" >&2
    echo "started with systemd-run" >&2
  fi
  extra=""
  if [ "$1" = terminal ]; then
    if command -v fastfetch >/dev/null 2>&1; then extra=" fastfetch"; else write_hello; extra=" hello"; fi
  fi
  echo "opened$extra $name"
}

# A short system summary for the terminal picture where fastfetch is missing.
write_hello() {
  cat > /tmp/bootables-hello.sh <<'HELLO'
. /etc/os-release
c=$(printf '\033[1;36m'); b=$(printf '\033[1m'); r=$(printf '\033[0m')
clear
printf '\n  %s%s%s\n\n' "$b" "${PRETTY_NAME:-$NAME}" "$r"
printf '  %s%-9s%s %s\n' "$c" Kernel "$r" "$(uname -r)"
printf '  %s%-9s%s %s\n' "$c" Desktop "$r" "${XDG_CURRENT_DESKTOP:-unknown} (${XDG_SESSION_TYPE:-unknown})"
printf '  %s%-9s%s %s\n' "$c" CPU "$r" "$(sed -n 's/^model name[^:]*: //p' /proc/cpuinfo | head -n 1)"
printf '  %s%-9s%s %s MiB\n' "$c" Memory "$r" "$(awk '/MemTotal/ {print int($2 / 1024)}' /proc/meminfo)"
printf '  %s%-9s%s %s\n' "$c" Shell "$r" "${SHELL##*/}"
[ -n "$IMAGE_ID" ] && printf '  %s%-9s%s %s\n' "$c" Image "$r" "$IMAGE_ID"
command -v flatpak >/dev/null 2>&1 && printf '  %s%-9s%s %s\n' "$c" Flatpaks "$r" "$(flatpak list --app 2>/dev/null | wc -l)"
printf '\n'
HELLO
  chmod 0644 /tmp/bootables-hello.sh
}

# Close first-run windows that would sit behind the showcase apps.
tidy() {
  # Steam starts with the session on gaming images and shows its sign-in
  # window over the desktop.
  for prog in plasma-welcome gnome-tour io.elementary.o yafti steam steamwebhelper; do
    pkill -u "$U" -x "$prog" >/dev/null 2>&1
  done
  # A process name stops at 15 characters, so match COSMIC's by command line.
  pkill -u "$U" -f cosmic-initial-setup >/dev/null 2>&1
  pkill -u "$U" -f gnome-initial-setup >/dev/null 2>&1
  # River shows no windows until a layout program runs, and wayblue's
  # start-up file, which starts one with its bar, isn't copied for a new
  # account. Run that file once for the session.
  if pgrep -u "$U" -x river >/dev/null 2>&1 && ! pgrep -u "$U" -x rivertile >/dev/null 2>&1; then
    init=""
    for f in "$H/.config/river/init" /etc/river/init /usr/etc/river/init; do
      [ -f "$f" ] && { init=$f; break; }
    done
    if [ -z "$init" ]; then
      echo "river: no start-up file" >&2
    elif ! env_lines=$(session_env 2>/dev/null); then
      echo "river: no session environment" >&2
    else
      vars="$(printf '%s\n' "$env_lines" | tr '\n' ' ')"
      # shellcheck disable=SC2086
      (cd "$H" && as_user env $vars HOME="$H" USER="$U" LOGNAME="$U" \
         setsid sh "$init" </dev/null >>/tmp/bootables-show.log 2>&1 3>&- &)
      sleep 3
      echo "river: ran $init; rivertile $(pgrep -u "$U" -x rivertile >/dev/null 2>&1 && echo running || echo 'not running')" >&2
    fi
  fi
  echo "tidied"
}

# COSMIC keeps its tiling gap in the theme. A wide gap for the medley lets
# the wallpaper show between the tiles; nogaps puts the old one back.
gaps() {
  [ -n "$H" ] || { echo "none"; return; }
  n=0
  for theme in Dark Light; do
    dir="$H/.config/cosmic/com.system76.CosmicTheme.$theme/v1"
    as_user mkdir -p "$dir" 2>/dev/null || continue
    if [ "$1" = on ]; then
      [ -f "$dir/gaps" ] && [ ! -f "$dir/gaps.bootables" ] && as_user cp "$dir/gaps" "$dir/gaps.bootables"
      printf '(0, 56)' | as_user tee "$dir/gaps" >/dev/null && n=$((n + 1))
    elif [ -f "$dir/gaps.bootables" ]; then
      as_user mv "$dir/gaps.bootables" "$dir/gaps" && n=$((n + 1))
    else
      rm -f "$dir/gaps" && n=$((n + 1))
    fi
  done
  [ $n -gt 0 ] && echo "gaps $1" || echo "none"
}

# Lay out the open windows for the medley picture, oldest at the back, where
# the desktop lets a script place them (Plasma, through a KWin script).
arrange() {
  env_lines=$(session_env) || { echo "nosession"; return; }
  vars="$(printf '%s\n' "$env_lines" | tr '\n' ' ')"
  case " $vars " in *XDG_CURRENT_DESKTOP=KDE*) ;; *) echo "none"; return;; esac
  cat > /tmp/bootables-arrange.js <<'JS'
var spots = [[760, 70, 1080, 640], [60, 150, 860, 560], [620, 520, 860, 440]];
var all = workspace.stackingOrder;
var wins = [];
for (var i = 0; i < all.length; i++) {
    var w = all[i];
    if (w.normalWindow && !w.minimized && !w.skipTaskbar) wins.push(w);
}
// The medley's own windows are the newest, at the top of the stack; leave
// older ones (an app that started with the session) where they are.
wins = wins.slice(Math.max(0, wins.length - spots.length));
for (var j = 0; j < wins.length && j < spots.length; j++) {
    var s = spots[j], w = wins[j];
    if (w.setMaximize) w.setMaximize(false, false);
    var g = {x: s[0], y: s[1], width: s[2], height: s[3]};
    if ("frameGeometry" in w) w.frameGeometry = g; else w.geometry = g;
}
JS
  chmod 0644 /tmp/bootables-arrange.js
  # shellcheck disable=SC2086,SC2016
  # qdbus is not on every Plasma system; busctl comes with systemd.
  if (cd "$H" && as_user env $vars sh -c '
      if q=$(command -v qdbus6 || command -v qdbus); then
        id=$($q org.kde.KWin /Scripting org.kde.kwin.Scripting.loadScript /tmp/bootables-arrange.js bootables) || exit 1
        $q org.kde.KWin /Scripting/Script$id org.kde.kwin.Script.run || $q org.kde.KWin /$id org.kde.kwin.Script.run
        sleep 1
        $q org.kde.KWin /Scripting org.kde.kwin.Scripting.unloadScript bootables
      else
        id=$(busctl --user call org.kde.KWin /Scripting org.kde.kwin.Scripting loadScript ss /tmp/bootables-arrange.js bootables | cut -d" " -f2) || exit 1
        [ -n "$id" ] || exit 1
        busctl --user call org.kde.KWin /Scripting/Script$id org.kde.kwin.Script run || busctl --user call org.kde.KWin /$id org.kde.kwin.Script run || exit 1
        sleep 1
        busctl --user call org.kde.KWin /Scripting org.kde.kwin.Scripting unloadScript s bootables
      fi' >&2); then
    echo "arranged"
  else
    echo "none"
  fi
}

# Switch the session to its dark style, where the desktop has one.
dark() {
  env_lines=$(session_env) || { echo "nosession"; return; }
  vars="$(printf '%s\n' "$env_lines" | tr '\n' ' ')"
  case " $vars " in
    *XDG_CURRENT_DESKTOP=KDE*) cmd="plasma-apply-colorscheme BreezeDark";;
    *XDG_CURRENT_DESKTOP=*GNOME*|*XDG_CURRENT_DESKTOP=Pantheon*|*XDG_CURRENT_DESKTOP=Budgie*)
      cmd="gsettings set org.gnome.desktop.interface color-scheme prefer-dark";;
    *) echo "none"; return;;
  esac
  # shellcheck disable=SC2086
  if (cd "$H" && as_user env $vars HOME="$H" sh -c "$cmd" >&2); then echo "dark"; else echo "none"; fi
}

# Stop the demo account's processes that aren't in the list given.
close_new() {
  for pid in $(demo_pids); do
    case "$1" in *" $pid "*) continue;; esac
    cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)
    case $cmd in ''|*dbus-daemon*|*dbus-broker*|*systemd*|*pipewire*|*wireplumber*) continue;; esac
    kill "$pid" 2>/dev/null && killed="$killed $pid"
  done
  # A window that hangs on the way out (a store still loading) stays on
  # screen, so stop what is left for good.
  sleep 2
  for pid in $killed; do kill -9 "$pid" 2>/dev/null; done
  killed=""
}

close_app() {
  case $STOP in
    flatpak:*) flatpak kill "${STOP#flatpak:}" >/dev/null 2>&1;;
    prog:*) pkill -u "$U" -f "${STOP#prog:}" >/dev/null 2>&1;;
  esac
  # Apps that hand off to a running service or a D-Bus activated copy
  # (Thunar, Xfce Terminal, app stores) leave their window open, so also
  # stop whatever the demo account started since the app was opened,
  # except the session's own buses and services.
  close_new "$BEFORE"
  STOP=""
  BEFORE=""
  echo "closed"
}

# Whether the demo account has a graphical session, from logind: a login
# screen that looks like a desktop is not one.
has_session() {
  command -v loginctl >/dev/null 2>&1 || { session_env >/dev/null 2>&1 && echo yes || echo no; return; }
  for s in $(timeout 10 loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do
    info=$(timeout 10 loginctl show-session "$s" -p Name -p Class -p Type -p State 2>/dev/null | tr '\n' ' ')
    case " $info " in *" Name=$U "*) ;; *) continue;; esac
    case " $info " in *" Class=user "*) ;; *) continue;; esac
    case " $info " in *" State=closing "*) continue;; esac
    # A session that ended at once (a desktop that failed to start) can
    # still be listed, so also look for its compositor or panel.
    case " $info " in *" Type=wayland "*|*" Type=x11 "*)
      session_env >/dev/null 2>&1 && { echo yes; return; };;
    esac
  done
  # Some session starters leave the type as tty, so also take a running
  # compositor or panel as a session.
  session_env >/dev/null 2>&1 && echo yes || echo no
}

# The session file to start for the listing's desktop: the one whose name
# matches it, or the first Wayland session, or the first X session.
# NixOS keeps its session files under /run/current-system, or only in the
# display manager's own list in the Nix store. The patterns are expanded
# where the list is read.
SESSION_DIRS="/usr/share/wayland-sessions /run/current-system/sw/share/wayland-sessions /nix/store/*-desktops/share/wayland-sessions /usr/share/xsessions /run/current-system/sw/share/xsessions /nix/store/*-desktops/share/xsessions"
session_file() {
  # By file name, shown name or desktop name, since Xfce on Wayland, say,
  # can be xfwl4.desktop named "Xfce Session (Wayland)".
  for dir in $SESSION_DIRS; do
    for f in "$dir"/*.desktop; do
      [ -f "$f" ] || continue
      [ -n "$1" ] || break
      words=$( { basename "$f" .desktop; sed -n 's/^\(Name\|DesktopNames\)=//p' "$f"; } | tr 'A-Z' 'a-z' | tr '\n' ' ')
      case " $words " in *"$1"*) echo "$f"; return 0;; esac
    done
  done
  # Otherwise the first session, leaving out plain compositors that only
  # show a terminal.
  for dir in $SESSION_DIRS; do
    for f in "$dir"/*.desktop; do
      [ -f "$f" ] || continue
      case $(basename "$f" .desktop) in weston*|cage*|*kiosk*|gamescope*) continue;; esac
      echo "$f"; return 0
    done
  done
  return 1
}

# After the login screen restarts into the demo account's session, end what
# is left of the old login screen, which can keep hold of the screen, and
# switch away and back so the new session draws (niri on Icefish).
after_restart() {
  for s in $(timeout 10 loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do
    info=$(timeout 10 loginctl show-session "$s" -p Name -p Class -p State 2>/dev/null | tr '\n' ' ')
    case " $info " in *" Name=$U "*) continue;; esac
    case " $info " in *" Class=greeter "*|*" State=closing "*)
      echo "ending old login screen session $s: $info" >&2
      timeout 10 loginctl terminate-session "$s" 2>/dev/null;;
    esac
  done
  command -v chvt >/dev/null 2>&1 || return 0
  vt=""
  for s in $(timeout 10 loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do
    info=$(timeout 10 loginctl show-session "$s" -p Name -p Class -p VTNr 2>/dev/null | tr '\n' ' ')
    case " $info " in *" Name=$U "*) ;; *) continue;; esac
    case " $info " in *" Class=user "*) vt=$(printf '%s\n' "$info" | sed -n 's/.*VTNr=\([0-9]*\).*/\1/p');; esac
  done
  [ -n "$vt" ] && [ "$vt" != 0 ] || return 0
  sleep 3; chvt 9; sleep 2; chvt "$vt"
  echo "switched to VT $vt" >&2
}

# Sign the demo account in by the display manager's own automatic login,
# for login screens the keyboard can't get past, then start the display
# manager again so it takes effect.
autologin() {
  echo "autologin: start $(date +%T)" >&2
  dm=$(basename "$(readlink -f /etc/systemd/system/display-manager.service 2>/dev/null)" .service)
  if [ -z "$dm" ] || [ "$dm" = display-manager ]; then
    for c in greetd sddm gdm lightdm lxdm ly; do
      timeout 10 systemctl cat "$c.service" >/dev/null 2>&1 && { dm=$c; break; }
    done
  fi
  echo "autologin: display manager ${dm:-none} $(date +%T)" >&2
  want=$(printf '%s' "$1" | tr 'A-Z' 'a-z')
  case $want in ''|other|none|tuna) want="";; kde) want=plasma;; esac
  f=$(session_file "$want") || { echo "none: no session file"; return; }
  echo "autologin: session $f $(date +%T)" >&2
  name=$(basename "$f" .desktop)
  ex=$(sed -n 's/^Exec=//p' "$f" | head -n 1 | sed -E 's/ *%[fFuUdDnNickvm]//g' | tr -d '\t\r')
  case $dm in
    greetd)
      # Start greetd on a copy of its own settings with an automatic login
      # added, through a drop-in that lasts until the next boot. Its settings
      # can live in the Nix store (Icefish), so the copy goes under /run.
      argv=$(timeout 10 systemctl show greetd.service -p ExecStart --value 2>/dev/null | sed -n 's/.*argv\[\]=\([^;]*\);.*/\1/p' | head -n 1)
      argv=$(printf '%s' "$argv" | sed 's/ *$//')
      [ -n "$argv" ] || argv="$(command -v greetd)"
      echo "autologin: greetd runs as $argv $(date +%T)" >&2
      src=$(printf '%s\n' "$argv" | sed -n 's/.*\(--config\|-c\) \{1,\}\([^ ]*\).*/\2/p')
      [ -f "$src" ] || src=/etc/greetd/config.toml
      [ -f "$src" ] || src=/usr/etc/greetd/config.toml
      new=/run/bootables-greetd.toml
      { [ -f "$src" ] && sed '/^\[initial_session\]/,/^\[/{/^\[initial_session\]/d;/^\[/!d}' "$src"; } > "$new"
      case $f in */xsessions/*) ex="startx $ex";; esac
      # A TOML string takes no bare backslash or double quote.
      tex=$(printf '%s' "$ex" | sed 's/\\/\\\\/g; s/"/\\"/g')
      printf '\n[initial_session]\ncommand = "%s"\nuser = "%s"\n' "$tex" "$U" >> "$new"
      case " $argv " in
        *" --config "*|*" -c "*) argv=$(printf '%s\n' "$argv" | sed "s#\(--config\|-c\) \{1,\}[^ ]*#--config $new#");;
        *) argv="$argv --config $new";;
      esac
      mkdir -p /run/systemd/system/greetd.service.d
      printf '[Service]\nExecStart=\nExecStart=%s\n' "$argv" > /run/systemd/system/greetd.service.d/zz-bootables-autologin.conf
      # greetd signs in automatically once a boot, and its run file says
      # it already has.
      rf=$(sed -n 's/^ *runfile *= *"\(.*\)".*/\1/p' "$new" | head -n 1)
      rm -f /run/greetd.run ${rf:+"$rf"};;
    sddm)
      mkdir -p /etc/sddm.conf.d
      printf '[Autologin]\nUser=%s\nSession=%s.desktop\n' "$U" "$name" > /etc/sddm.conf.d/zz-bootables-autologin.conf;;
    lightdm)
      getent group autologin >/dev/null 2>&1 || groupadd -r autologin 2>/dev/null
      usermod -aG autologin "$U" 2>/dev/null
      mkdir -p /etc/lightdm/lightdm.conf.d
      printf '[Seat:*]\nautologin-user=%s\nautologin-session=%s\nautologin-user-timeout=0\n' "$U" "$name" > /etc/lightdm/lightdm.conf.d/zz-bootables-autologin.conf;;
    gdm)
      mkdir -p /etc/gdm
      printf '[daemon]\nAutomaticLoginEnable=True\nAutomaticLogin=%s\n' "$U" > /etc/gdm/custom.conf
      mkdir -p /var/lib/AccountsService/users
      printf '[User]\nSession=%s\n' "$name" > "/var/lib/AccountsService/users/$U";;
    *) echo "none: display manager ${dm:-unknown}"; return;;
  esac
  echo "autologin: $dm with $name ($ex)" >&2
  # Answer first and restart after: on a busy system a restart can take
  # longer than the screenshot script waits.
  (sleep 1; timeout 120 systemctl daemon-reload; timeout 120 systemctl reset-failed "$dm"; timeout 120 systemctl restart "$dm"
   sleep 8; after_restart) >/dev/null 2>&1 3>&- &
  echo "restarted $dm $name"
}

# What the screenshot script prints when signing in or opening apps went
# wrong, on one line: the sessions, the login screen's and the demo
# account's recent log, and the login screen's settings.
report() {
  UID_DEMO=$(id -u "$U" 2>/dev/null)
  dm=$(basename "$(readlink -f /etc/systemd/system/display-manager.service 2>/dev/null)" .service)
  out=$( {
    echo "dm=$dm default=$(systemctl get-default 2>/dev/null)"
    loginctl list-sessions --no-legend 2>/dev/null
    for s in $(timeout 5 loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do
      timeout 5 loginctl show-session "$s" -p Name -p Class -p Type -p State -p VTNr 2>/dev/null | tr '\n' ' '; echo
    done
    # shellcheck disable=SC2086
    ls -d $SESSION_DIRS 2>/dev/null | tr '\n' ' '; echo
    grep -v '^#' /etc/greetd/config.toml 2>/dev/null | grep . | tr '\n' ' '; echo
    timeout -s KILL 10 ps -u "$U" -o pid=,comm=,args= 2>/dev/null | cut -c1-120 | head -40
    ls -la "/run/user/$UID_DEMO" 2>/dev/null | awk '{print $1, $NF}' | tr '\n' ' '; echo
    # What the apps opened for the pictures said, before the long journals.
    echo "app log:"; grep -v '^Module ' /tmp/bootables-show.log 2>/dev/null | tail -n 25
    for p in river rivertile riverctl; do command -v "$p" >/dev/null 2>&1 && echo "$p: $("$p" -version 2>&1 | head -n 1)"; done
    timeout 5 journalctl -b --no-pager -o cat -n 25 -u "$dm" 2>/dev/null
    timeout 5 journalctl -b --no-pager -o cat -n 40 _UID="$UID_DEMO" 2>/dev/null
    timeout 5 journalctl -b --no-pager -o short-monotonic -n 30 -u bootables-show 2>/dev/null
  } 2>&1 | tr -d '\r' | cut -c1-200 | tr '\n' '|' | cut -c1-14000 )
  # Exactly one line back, or the next answers would be out of step.
  printf '%s\n' "$out"
}

# COSMIC reads its tiling gap from the theme when the session starts, so set
# the wide gap now, before anyone signs in.
if command -v cosmic-comp >/dev/null 2>&1 && UID_DEMO=$(id -u "$U" 2>/dev/null) && [ -d "$H" ]; then
  gaps on >/dev/null 2>&1
fi

# Nizho boots to the console for its own setup, which the demo account
# skips, so start its login screen.
if [ "$(systemctl get-default 2>/dev/null)" = multi-user.target ] && [ -e /etc/systemd/system/display-manager.service ]; then
  systemctl start display-manager.service >/dev/null 2>&1 &
fi

if command -v flatpak >/dev/null 2>&1; then
  (for _ in 1 2 3 4 5 6 7 8 9 10; do
     flatpak update --appstream --system -y >>/tmp/bootables-appstream.log 2>&1 && appstream_ready && break
     sleep 15
   done
   touch /run/bootables-appstream.done) &
fi

# A read on the port ends at once while the host has nothing connected to
# it, so keep opening it again until the screenshot script connects.
while :; do
  exec 3<>"$port"
  while IFS= read -r line <&3; do
    # shellcheck disable=SC2086
    set -- $line
    case $1 in
      open) open_app "$2" >&3;;
      close) close_app >&3;;
      ping) echo pong >&3;;
      tidy) tidy >&3;;
      mark) session_env >/dev/null 2>&1; MARK=" $(demo_pids | tr '\n' ' ') "; echo "marked" >&3;;
      closeall) close_new "$MARK"; MARK=""; echo "closed" >&3;;
      dark) dark >&3;;
      arrange) arrange >&3;;
      session) has_session >&3;;
      report) report >&3;;
      autologin) autologin "$2" >&3;;
      desktop) { session_env 2>/dev/null | sed -n 's/^XDG_CURRENT_DESKTOP=//p' | head -n 1 | grep . || echo "none"; } >&3;;
      gaps) gaps on >&3;;
      nogaps) gaps off >&3;;
      *) echo "unknown" >&3;;
    esac
  done
  exec 3>&-
  sleep 2
done
