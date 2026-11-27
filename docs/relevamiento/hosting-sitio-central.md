# Hosting del sitio central — relevamiento (26/11/2026)

Contexto: el relay pasa a ser el **sitio central** de varios usuarios (cadenas, cuentas, presencia, voces del DJ y, por
ahora, el audio de cada receptor hacia el celular de su dueño). Hoy corre en **Render gratis**, que incluye **5 GB de
tráfico saliente por mes** (y sin tarjeta, al pasarse, suspende *todos* los servicios gratuitos hasta fin de mes).

**Decisión (26/11):** seguir desarrollando en Render. Cuando la plataforma ande, o cuando se agote el límite, evaluar el
pase; el candidato es **OVHcloud VPS-1**. Tarea: CASSETTE-FM (ver Beans, "Evaluar pase del sitio central a OVH").

## Qué necesita

aiohttp con WebSockets largos (el puente de cada PC) y audio en vivo, más un Postgres chico (cuentas, invitaciones,
catálogos). Tráfico estimado con el audio pasando por el sitio: 5 amigos × 2 h/día × 30 días = 300 h/mes →
**~13 GB/mes a 96 kbps** (~4 GB a 32 kbps). Si el audio de cada receptor viaja por Tailscale (PC propia → celular propio),
el sitio solo sirve estado y voces (<1 GB/mes) y Render alcanza.

## Las cuatro mejores (páginas oficiales, noviembre de 2026)

| | OVHcloud VPS-1 | DigitalOcean Basic | Fly.io | Koyeb |
|---|---|---|---|---|
| Costo/mes | desde **US$ 4,54** | **US$ 4** / **US$ 6** | ~US$ 2,19–3,69 dentro de **US$ 5 de uso gratis por mes** (con tarjeta) | **US$ 29** (Pro) para cuentas nuevas |
| CPU / RAM | 2 vCores / 4 GB | 1 vCPU / 512 MiB · 1 GiB | shared-1x 256 MB / 512 MB | (gratis, solo cuentas viejas: 0,1 vCPU / 512 MB) |
| Disco | 40 GB NVMe | 10 / 25 GiB SSD | volumen US$ 0,15/GB-mes | gratis sin volúmenes persistentes |
| Tráfico | **ilimitado**, puerto 500 Mbps | 500 / 1.000 GiB incluidos, después US$ 0,01/GiB | US$ 0,02/GB (NA/EU), 0,04 (Sudamérica), sin cupo incluido | 100 GB gratis según FAQ |
| ¿Se duerme? | no | no | no (si se deja prendido) | gratis: tras 1 h sin tráfico |
| Sudamérica | ubicaciones sin confirmar | no | **São Paulo** (`gru`, ~1,6×) | no (Frankfurt / Washington) |
| Tope de gasto | precio fijo, sin cargos por uso | precio tope mensual | **sin tope** de gasto | — |

### OVHcloud (el candidato)

- **A favor:** el mejor por precio, tráfico ilimitado (en Asia-Pacífico hay cupo de 1–4 TB y después baja a 10 Mbps),
  anti-DDoS incluido y no medido, 4 GB de RAM (entra Postgres y hasta Coolify).
- **Gasto:** no hay "tope de gasto" porque un VPS no tiene cargos por uso. Lo que sí puede cobrar más: opciones extra
  (backups premium, snapshots, IP o disco adicionales; ojo con los meses gratis de backup premium), **Public Cloud** (otro
  producto, por consumo, solo deja de cobrar borrando el proyecto: no crear ninguno) y la renovación automática (viene
  prendida; se apaga desde el menú del VPS). Impago: suspensión a los 7 días, no acumula deuda.
- **Complejidad real:** una tarde para dejarlo andando (cuenta —puede haber revisión manual—, VPS Debian/Ubuntu con clave
  SSH, `ufw` 22/80/443, `unattended-upgrades`, Docker Compose con relay + Postgres + **Caddy** para TLS automático,
  certificado para el `vps-xxxx.vps.ovh.net` que trae o un subdominio de DuckDNS, rotación de logs, `pg_dump` diario,
  chequeo externo con UptimeRobot o healthchecks.io). Después, ~15–30 min por mes. Deploy: `docker compose pull && up -d`
  por SSH (o Watchtower). Coolify da un panel tipo Render (1–2 GB de RAM).
- **Pendiente de verificar en el configurador:** IVA, letra chica del "ilimitado", ubicaciones.

### Los demás

- **DigitalOcean:** el más predecible; el de US$ 6 va cómodo con Postgres adentro. Sin región en Sudamérica.
- **Fly.io:** lo más parecido a Render y con São Paulo; casi todo entra en los US$ 5 gratis, pero sin tope de gasto y con
  cargos que aparecen solos (IPv4 dedicada US$ 2, volúmenes cobrados con la máquina apagada, snapshots desde 01/2026, RAM
  de US$ 5 a 6 por GB desde 10/2026).
- **Koyeb + Supabase (descartado):** Koyeb lo compró Mistral AI (17/02/2026) y las cuentas nuevas tienen que suscribirse a
  un plan pago (Pro, US$ 29/mes). Supabase gratis: 500 MB de base, **5 GB de tráfico que incluye las respuestas de la base**,
  **pausa tras una semana sin actividad** (sin definir qué cuenta), sin backups automáticos, conexión directa solo IPv6 (con
  IPv4 hay que ir por el pooler; en modo transacción no hay *prepared statements*, que `asyncpg` usa por defecto). Dos
  proveedores, dos juegos de límites.

### Descartados

- **Hetzner:** tres subas en 2026 (algunas de más del 200 %) y los planes CX/CAX no se pueden contratar desde hace meses.
- **Oracle Always Free:** recorte a la mitad en julio de 2026, recupera instancias "ociosas", reportes de instancias
  deshabilitadas y falta de capacidad.
- **Railway:** US$ 5 fijos + US$ 0,05/GB; no aporta frente a DigitalOcean.
- **Contabo:** barato pero mala reputación (2,1/5 en G2) y más lento.
- **Cloudflare (Workers + Durable Objects):** tráfico gratis, pero obliga a reescribir el relay en JS/TS. Para pensar
  cuando llegue la reproducción en el navegador.

Limitación del relevamiento: no aparecieron hilos de Reddit ni Hacker News; los "problemas ocultos" salen de blogs y
comparativas (algunas de los propios proveedores).

## Fuentes

- OVHcloud: [VPS](https://www.ovhcloud.com/en/vps/), [VPS sin medición](https://www.ovhcloud.com/en/vps/unmetered-vps/),
  [renovación automática](https://docs.ovhcloud.com/en/guides/account-and-service-management/managing-billing-payments-and-services/automatic-renewal),
  [FAQ de facturación](https://docs.ovhcloud.com/en/guides/account-and-service-management/managing-billing-payments-and-services/faq-billing),
  [FAQ Public Cloud](https://docs.ovhcloud.com/en/guides/public-cloud/cross-functional/faq-pci),
  [anti-DDoS](https://ovhcloud.com/en/security/anti-ddos/)
- DigitalOcean: [precios de Droplets](https://www.digitalocean.com/pricing/droplets),
  [docs de precios](https://docs.digitalocean.com/products/droplets/details/pricing/)
- Fly.io: [precios (docs)](https://docs.fly.io/about/pricing), [precios (completo)](https://fly.io/pricing?view=full),
  [costos ocultos](https://sota.io/blog/fly-io-hidden-costs-2026)
- Koyeb: [blog sobre Mistral](https://www.koyeb.com/blog/koyeb-is-joining-mistral-ai-to-build-the-future-of-ai-infrastructure),
  [TechCrunch](https://techcrunch.com/2026/02/17/mistral-ai-buys-koyeb-in-first-acquisition-to-back-its-cloud-ambitions),
  [FAQ de precios](https://www.koyeb.com/docs/faqs/pricing), [scale to zero](https://www.koyeb.com/docs/run-and-scale/scale-to-zero)
- Supabase: [precios](https://supabase.com/pricing), [plan gratis](https://supabase.com/docs/guides/platform/billing-on-free-plan),
  [tráfico](https://supabase.com/docs/guides/platform/manage-your-usage/egress),
  [conexión a Postgres](https://supabase.com/docs/guides/database/connecting-to-postgres)
- Render: [ancho de banda](https://render.com/docs/outbound-bandwidth), [plan gratis](https://render.com/docs/free)
- Hetzner: [Northflank](https://northflank.com/blog/hetzner-cloud-server-price-increases), [heise](https://heise.de/-11333037),
  [Bitdoze](https://www.bitdoze.com/hetzner-cloud-cost-optimized-plans/)
- Oracle: [Always Free](https://docs.oracle.com/iaas/Content/FreeTier/resourceref.htm),
  [InfoQ](https://infoq.com/news/2026/07/oracle-cloud-free-tier-limits/)
- Railway: [precios](https://docs.railway.com/reference/pricing/plans); Contabo: [G2](https://www.g2.com/compare/contabo-vs-hetzner)
