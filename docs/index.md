---
layout: home

hero:
  name: BookMerch
  text: MAD WAYS Studio
  tagline: Estudio de diseño de merch literario impulsado por IA. Subí un libro en PDF y obtené ideas, arte y artefactos de impresión listos para producción.
  image:
    src: /bookmark.svg
    alt: BookMerch
  actions:
    - theme: brand
      text: Empezar
      link: /guia/empezar
    - theme: alt
      text: Referencia de API
      link: /arquitectura/api
    - theme: alt
      text: Inventario del repo
      link: /estructura/inventario

features:
  - icon: 📚
    title: Análisis de libros
    details: "Ollama lee el libro completo por fragmentos, extrae esencia, personajes y tono real, y genera ideas de merch con identidad literaria."
  - icon: 🎨
    title: Arte con Flux + ComfyUI
    details: "Ideas → prompts enriquecidos con estilos aprendidos → renders, mockups frente/reverso y print-ready con fondo transparente."
  - icon: 🖨️
    title: Artefactos de producción
    details: "Color profile Pantone TPX, SVG de serigrafía por capas de tinta, copy editorial y guías de tallas/etiqueta."
  - icon: 🧠
    title: Sistema que aprende
    details: "StyleLearner, Gemini Teacher y SelfTeacher destilan few-shots que mejoran cada generación sin re-entrenar el modelo."
  - icon: ⚙️
    title: Arquitectura hexagonal
    details: "Backend FastAPI con ports & adapters, orquestador de VRAM dedicado y un único GPU worker consumiendo la cola de Redis."
  - icon: 🐳
    title: Docker Compose
    details: "11 servicios orquestados: PostgreSQL 16, Redis 7, MinIO, Ollama, ComfyUI-GGUF, gateway con rate-limit y nginx."
---

## Documentación

| Sección | Contenido |
|---|---|
| [Guía · Empezar](/guia/empezar) | Requisitos, puesta en marcha y primeros pasos |
| [Guía · Despliegue](/guia/despliegue) | Despliegue, migraciones, seguridad, backups, troubleshooting |
| [Guía · Operación diaria](/guia/operacion) | Comandos Docker-WSL2, republicar setup, logs, health |
| [Arquitectura · Visión general](/arquitectura/vision) | Capas, comunicación, persistencia, flujo de jobs |
| [Arquitectura · API](/arquitectura/api) | Referencia completa de endpoints |
| [Arquitectura · Creatividad](/arquitectura/creatividad) | Cómo se decide cada diseño y dónde ajustarlo |
| [Arquitectura · Cerebro de ideas](/arquitectura/cerebro_ideas) | Cerebro creativo + técnico: qué contar y qué se puede producir bien |
| [Frontend · Interfaz Vue](/frontend/vue) | La nueva interfaz MAD WAYS Studio |
| [Organización · Equipo](/org/equipo) | Roles, responsabilidades y flujos de handoff del equipo de agentes |
| [Estructura · Inventario](/estructura/inventario) | Mapa archivo por archivo del repositorio |
| [Cambios · Bugs conocidos](/cambios/conocidos) | Deuda técnica y mejoras pendientes |
| [Cambios · Historial](/cambios/historial) | Notas de iteraciones v36 → v62 |