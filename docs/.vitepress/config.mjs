import { defineConfig } from 'vitepress'

export default defineConfig({
  title: 'BookMerch Docs',
  description: 'Documentación técnica y operativa de BookMerch — MAD WAYS Studio',
  lang: 'es-ES',
  cleanUrls: true,
  lastUpdated: true,

  markdown: {
    linkify: false,
  },

  head: [
    ['meta', { name: 'theme-color', content: '#fbbf24' }],
  ],

  themeConfig: {
    nav: [
      { text: 'Inicio', link: '/' },
      { text: 'Guía', link: '/guia/empezar' },
      { text: 'Arquitectura', link: '/arquitectura/vision' },
      { text: 'API', link: '/arquitectura/api' },
      { text: 'Frontend', link: '/frontend/vue' },
      { text: 'Equipo', link: '/org/equipo' },
      { text: 'Estructura', link: '/estructura/inventario' },
    ],

    sidebar: [
      {
        text: 'Guía',
        collapsed: false,
        items: [
          { text: 'Empezar', link: '/guia/empezar' },
          { text: 'Despliegue', link: '/guia/despliegue' },
          { text: 'Operación diaria', link: '/guia/operacion' },
        ],
      },
      {
        text: 'Arquitectura',
        collapsed: false,
        items: [
          { text: 'Visión general', link: '/arquitectura/vision' },
          { text: 'Referencia de API', link: '/arquitectura/api' },
          { text: 'Sistema de creatividad', link: '/arquitectura/creatividad' },
        ],
      },
      {
        text: 'Frontend',
        collapsed: false,
        items: [
          { text: 'Interfaz Vue (MAD WAYS Studio)', link: '/frontend/vue' },
        ],
      },
      {
        text: 'Estructura del repositorio',
        collapsed: false,
        items: [
          { text: 'Inventario por archivo', link: '/estructura/inventario' },
        ],
      },
      {
        text: 'Organización',
        collapsed: false,
        items: [
          { text: 'Equipo de desarrollo', link: '/org/equipo' },
        ],
      },
      {
        text: 'Cambios y deuda técnica',
        collapsed: false,
        items: [
          { text: 'Bugs y mejoras conocidas', link: '/cambios/conocidos' },
          { text: 'Historial de versiones', link: '/cambios/historial' },
        ],
      },
      {
        text: 'Pruebas',
        collapsed: false,
        items: [
          { text: 'Regresión 2026-09-19 (B2/B3)', link: '/pruebas/2026-09-19-regresion-completa' },
        ],
      },
    ],

    outline: {
      label: 'En esta página',
      level: [2, 3],
    },

    docFooter: {
      prev: 'Anterior',
      next: 'Siguiente',
    },

    search: {
      provider: 'local',
      options: {
        translations: {
          button: { buttonText: 'Buscar', buttonAriaLabel: 'Buscar' },
          modal: {
            noResultsText: 'Sin resultados para',
            resetButtonTitle: 'Limpiar',
            footer: { selectText: 'para seleccionar', navigateText: 'para navegar' },
          },
        },
      },
    },

    socialLinks: [
      { icon: 'github', link: 'https://github.com/Santiagoherazo/bookmerch' },
    ],

    footer: {
      message: 'BookMerch · MAD WAYS Studio',
      copyright: 'Documentación del repositorio — sesión 2026-09-19',
    },
  },
})