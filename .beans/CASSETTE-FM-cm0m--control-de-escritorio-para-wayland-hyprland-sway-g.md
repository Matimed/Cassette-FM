---
# CASSETTE-FM-cm0m
title: 'Control de escritorio para Wayland (Hyprland, Sway, GNOME, KDE): equivalente al applet y al dial'
status: todo
type: feature
created_at: 2026-11-30T17:11:22Z
updated_at: 2026-11-30T17:11:22Z
parent: CASSETTE-FM-k960
---

Hoy el applet y el dial son de Cinnamon (X11/Muffin): en Wayland solo quedan la CLI, la web y las teclas multimedia por MPRIS. Caso real: un amigo de la plataforma en Arch con Hyprland (Omarchy, 30/11).
Objetivo: lo mismo que el applet con cadenas (plan 4) sobre la API local 127.0.0.1:7710 (/estado, /api/cadenas, /api/sintonizar, /api/icono): menú por cadenas con presencia, y un dial con ◀ ▶ emisora, ▲ ▼ cadena, + − volumen y Espacio para mutear.
Idea a evaluar: un módulo custom de Waybar (estado y menú) más el dial como ventana layer-shell (GTK4 + gtk4-layer-shell, Python), con su atajo en la config del compositor. Reutilizar la lógica pura de applet/…/logic.js o portarla, y que instalar.sh lo ofrezca cuando no hay Cinnamon.
