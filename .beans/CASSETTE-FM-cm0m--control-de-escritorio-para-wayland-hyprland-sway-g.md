---
# CASSETTE-FM-cm0m
title: 'Control de escritorio para Wayland (Hyprland, Sway, GNOME, KDE): equivalente al applet y al dial'
status: in-progress
type: feature
created_at: 2026-11-30T17:11:22Z
updated_at: 2026-11-30T17:11:22Z
parent: CASSETTE-FM-k960
---

Hoy el applet y el dial son de Cinnamon (X11/Muffin): en Wayland solo quedan la CLI, la web y las teclas multimedia por MPRIS. Caso real: un amigo de la plataforma en Arch con Hyprland (Omarchy, 30/11).
Objetivo: lo mismo que el applet con cadenas (plan 4) sobre la API local 127.0.0.1:7710 (/estado, /api/cadenas, /api/sintonizar, /api/icono): menú por cadenas con presencia, y un dial con ◀ ▶ emisora, ▲ ▼ cadena, + − volumen y Espacio para mutear.
Idea a evaluar: un módulo custom de Waybar (estado y menú) más el dial como ventana layer-shell (GTK4 + gtk4-layer-shell, Python), con su atajo en la config del compositor. Reutilizar la lógica pura de applet/…/logic.js o portarla, y que instalar.sh lo ofrezca cuando no hay Cinnamon.

Fase 1 hecha el 30/11 en la rama `escritorio-wayland` (diseño en docs/superpowers/specs/2026-11-30-wayland-fase-1-design.md): `cassette waybar` (módulo con las barritas del applet y el casete), `cassette dial --ventana` (el dial de la terminal en su ventana; el atajo lo abre y lo cierra) y `cassette wayland` (Waybar si está; en Hyprland, Super+Alt+R en Lua o hyprlang, verificado con `hyprctl configerrors`). `instalar.sh` lo ofrece en Wayland fuera de Cinnamon. Fase 2 hecha el mismo día (diseño en docs/superpowers/specs/2026-11-30-wayland-fase-2-dial-de-logos-design.md): el dial de logos del applet en GTK3 + gtk-layer-shell (`dial_gtk.py`, con el Python del sistema), que abre `dial --ventana` si hay GTK3; `instalar.sh` instala los paquetes. GTK3 y no GTK4: gtk4-layer-shell no está en Mint 22 ni Ubuntu 24.04. Falta: la prueba real en el equipo del amigo (Arch + Hyprland), sobre todo con layer-shell, que en esta PC (X11) no se puede ver.
