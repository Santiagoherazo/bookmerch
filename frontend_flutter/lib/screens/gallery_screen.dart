// ── Gallery Screen v23 ────────────────────────────────────────────────────────
// FIX 6: Módulo de catálogos — genera imágenes baja fidelidad con marca de agua,
//         selección múltiple y cola de generación de imágenes
// FIX 7: Check-button para seleccionar múltiples diseños
// FIX 8: Barra de progreso 0-100 en generación

import 'package:flutter/material.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:provider/provider.dart';
import 'package:cached_network_image/cached_network_image.dart';
import '../services/api_service.dart';
import '../services/session_service.dart';

class GalleryScreen extends StatefulWidget {
  const GalleryScreen({super.key});
  @override
  State<GalleryScreen> createState() => _GalleryScreenState();
}

class _GalleryScreenState extends State<GalleryScreen>
    with SingleTickerProviderStateMixin {
  late TabController _tabs;

  @override
  void initState() {
    super.initState();
    _tabs = TabController(length: 2, vsync: this);
  }

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Galería & Catálogos'),
        bottom: TabBar(
          controller: _tabs,
          tabs: const [
            Tab(text: '🖼️ Galería'),
            Tab(text: '📁 Catálogos'),
          ],
          labelStyle: GoogleFonts.spaceGrotesk(fontWeight: FontWeight.w700),
        ),
      ),
      body: TabBarView(
        controller: _tabs,
        children: const [
          _GalleryTab(),
          _CatalogTab(),   // FIX 6
        ],
      ),
    );
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// GALLERY TAB
// ─────────────────────────────────────────────────────────────────────────────

class _GalleryTab extends StatefulWidget {
  const _GalleryTab();
  @override
  State<_GalleryTab> createState() => _GalleryTabState();
}

class _GalleryTabState extends State<_GalleryTab> {
  List<Map<String, dynamic>> _designs = [];
  bool _loading  = true;
  bool _selMode  = false;
  final Set<String> _selected = {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final api     = context.read<ApiService>();
      final designs = await api.getDesigns();
      setState(() { _designs = designs; _loading = false; });
    } catch (_) {
      setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_designs.isEmpty) {
      return Center(child: Column(mainAxisSize: MainAxisSize.min, children: [
        const Text('🖼️', style: TextStyle(fontSize: 48)),
        const SizedBox(height: 12),
        Text('Sin diseños todavía', style: GoogleFonts.spaceGrotesk(
            color: Colors.white70, fontSize: 16, fontWeight: FontWeight.w700)),
        const SizedBox(height: 8),
        const Text('Genera diseños desde el Studio', style: TextStyle(color: Colors.white38)),
        const SizedBox(height: 20),
        ElevatedButton(
          onPressed: () => Navigator.pushNamed(context, '/studio'),
          child: const Text('Ir al Studio'),
        ),
      ]));
    }

    return Column(children: [
      // Toolbar de selección
      if (_selMode)
        _SelectionToolbar(
          count: _selected.length,
          total: _designs.length,
          onSelectAll: () => setState(() {
            _selected.addAll(_designs.map((d) => d['id'] as String? ?? ''));
          }),
          onClear: () => setState(() => _selected.clear()),
          onExitMode: () => setState(() { _selMode = false; _selected.clear(); }),
          onAddToCatalog: _selected.isNotEmpty ? _addSelectedToCatalog : null,
        )
      else
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
          child: Row(children: [
            Text('${_designs.length} diseños',
                style: const TextStyle(color: Colors.white38, fontSize: 12)),
            const Spacer(),
            TextButton.icon(
              icon: const Icon(Icons.checklist_rounded, size: 16),
              label: const Text('Seleccionar'),
              style: TextButton.styleFrom(foregroundColor: Colors.white54),
              onPressed: () => setState(() => _selMode = true),
            ),
          ]),
        ),

      Expanded(
        child: RefreshIndicator(
          onRefresh: _load,
          child: GridView.builder(
            padding: const EdgeInsets.all(12),
            gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
              crossAxisCount: 2, crossAxisSpacing: 10, mainAxisSpacing: 10,
              childAspectRatio: 0.78,
            ),
            itemCount: _designs.length,
            itemBuilder: (ctx, i) {
              final d  = _designs[i];
              final id = d['id'] as String? ?? '';
              return _DesignTile(
                design:     d,
                selMode:    _selMode,
                isSelected: _selected.contains(id),
                onToggle:   () => setState(() {
                  _selected.contains(id) ? _selected.remove(id) : _selected.add(id);
                }),
                onTap: () => _showDesignDetail(d),
              );
            },
          ),
        ),
      ),
    ]);
  }

  void _addSelectedToCatalog() {
    final selDesigns = _designs.where((d) => _selected.contains(d['id'])).toList();
    setState(() { _selMode = false; _selected.clear(); });
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      content: Text('${selDesigns.length} diseños agregados al catálogo'),
      backgroundColor: const Color(0xFF7C5CFC),
      action: SnackBarAction(
        label: 'Ver',
        textColor: const Color(0xFFE8FF47),
        onPressed: () {
          // Navegar al tab de catálogos
        },
      ),
    ));
  }

  void _showDesignDetail(Map<String, dynamic> d) {
    final api = context.read<ApiService>();
    showModalBottomSheet(
      context: context,
      backgroundColor: Colors.transparent,
      isScrollControlled: true,
      builder: (_) => _DesignDetailSheet(design: d, api: api),
    );
  }
}

// ── Toolbar de selección múltiple ─────────────────────────────────────────────

class _SelectionToolbar extends StatelessWidget {
  final int count, total;
  final VoidCallback onSelectAll, onClear, onExitMode;
  final VoidCallback? onAddToCatalog;

  const _SelectionToolbar({
    required this.count, required this.total,
    required this.onSelectAll, required this.onClear,
    required this.onExitMode, this.onAddToCatalog,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      color: const Color(0xFF7C5CFC).withOpacity(0.1),
      child: Row(children: [
        GestureDetector(onTap: onExitMode,
            child: const Icon(Icons.close_rounded, size: 20, color: Colors.white54)),
        const SizedBox(width: 10),
        Text('$count seleccionado${count != 1 ? 's' : ''}',
            style: GoogleFonts.spaceGrotesk(
                color: Colors.white, fontWeight: FontWeight.w600, fontSize: 13)),
        const Spacer(),
        if (count < total)
          TextButton(
            onPressed: onSelectAll,
            style: TextButton.styleFrom(foregroundColor: Colors.white54),
            child: const Text('Todos', style: TextStyle(fontSize: 12)),
          ),
        if (count > 0)
          TextButton(
            onPressed: onClear,
            style: TextButton.styleFrom(foregroundColor: Colors.white54),
            child: const Text('Ninguno', style: TextStyle(fontSize: 12)),
          ),
        const SizedBox(width: 4),
        ElevatedButton.icon(
          icon: const Icon(Icons.folder_special_rounded, size: 14),
          label: const Text('Al catálogo', style: TextStyle(fontSize: 12)),
          style: ElevatedButton.styleFrom(
            backgroundColor: count > 0 ? const Color(0xFFE8FF47) : Colors.white12,
            foregroundColor: count > 0 ? Colors.black : Colors.white24,
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
          ),
          onPressed: onAddToCatalog,
        ),
      ]),
    );
  }
}

// ── Design tile ───────────────────────────────────────────────────────────────

class _DesignTile extends StatelessWidget {
  final Map<String, dynamic> design;
  final bool selMode, isSelected;
  final VoidCallback onToggle, onTap;

  const _DesignTile({
    required this.design, required this.selMode,
    required this.isSelected, required this.onToggle, required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final api      = context.read<ApiService>();
    final id       = design['id'] as String? ?? '';
    final garment  = design['garment_type'] as String? ?? '';
    final status   = design['status'] as String? ?? '';
    // v62 (auditoría): los diseños en 'awaiting_approval' ya tienen imagen
    // renderizada (innerside) — mostrarla en la galería en lugar del spinner.
    final isDone   = status == 'done' || status == 'awaiting_approval';

    return GestureDetector(
      onTap: selMode ? onToggle : onTap,
      onLongPress: selMode ? null : onToggle,
      child: Stack(children: [
        Container(
          decoration: BoxDecoration(
            color: const Color(0xFF1A1A1A),
            borderRadius: BorderRadius.circular(14),
            border: Border.all(
              color: isSelected
                  ? const Color(0xFFE8FF47)
                  : Colors.white.withOpacity(0.07),
              width: isSelected ? 2 : 1,
            ),
          ),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            // Imagen
            Expanded(child: ClipRRect(
              borderRadius: const BorderRadius.vertical(top: Radius.circular(13)),
              child: isDone
                  ? CachedNetworkImage(
                      imageUrl: api.designImageUrl(id),
                      httpHeaders: api.imageAuthHeaders,
                      fit: BoxFit.cover, width: double.infinity,
                      placeholder: (_, __) => const Center(
                          child: CircularProgressIndicator(strokeWidth: 2,
                              valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)))),
                      errorWidget: (_, __, ___) => const Center(
                          child: Icon(Icons.broken_image_rounded, color: Colors.white24, size: 32)),
                    )
                  : Center(child: Column(mainAxisSize: MainAxisSize.min, children: [
                      const SizedBox(width: 20, height: 20,
                          child: CircularProgressIndicator(strokeWidth: 2,
                              valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)))),
                      const SizedBox(height: 6),
                      Text(status, style: const TextStyle(color: Colors.white38, fontSize: 10)),
                    ])),
            )),
            // Footer
            Padding(
              padding: const EdgeInsets.fromLTRB(10, 7, 10, 8),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(design['idea_nombre'] as String? ?? 'Diseño',
                    style: GoogleFonts.spaceGrotesk(
                        color: Colors.white, fontWeight: FontWeight.w600, fontSize: 12),
                    maxLines: 1, overflow: TextOverflow.ellipsis),
                const SizedBox(height: 2),
                Text(garment, style: const TextStyle(color: Colors.white38, fontSize: 10)),
              ]),
            ),
          ]),
        ),
        // Checkbox de selección
        if (selMode || isSelected)
          Positioned(top: 8, left: 8, child: AnimatedContainer(
            duration: const Duration(milliseconds: 150),
            width: 22, height: 22,
            decoration: BoxDecoration(
              color: isSelected ? const Color(0xFFE8FF47) : Colors.black54,
              shape: BoxShape.circle,
              border: Border.all(
                  color: isSelected ? const Color(0xFFE8FF47) : Colors.white38),
            ),
            child: isSelected
                ? const Icon(Icons.check_rounded, size: 14, color: Colors.black)
                : null,
          )),
      ]),
    );
  }
}

// ── Design detail sheet ───────────────────────────────────────────────────────

class _DesignDetailSheet extends StatelessWidget {
  final Map<String, dynamic> design;
  final ApiService api;
  const _DesignDetailSheet({required this.design, required this.api});

  @override
  Widget build(BuildContext context) {
    final id      = design['id'] as String? ?? '';
    final nombre  = design['idea_nombre'] as String? ?? '';
    final garment = design['garment_type'] as String? ?? '';
    final style   = design['style'] as String? ?? '';

    // Tech Pack fields
    final narrative          = design['narrative'] as Map<String, dynamic>?;
    final printSvgUrl        = design['print_svg_url'] as String?;
    final colorProfileSvgUrl = design['color_profile_svg_url'] as String?;
    final colorData          = design['color_profile_data'] as Map<String, dynamic>?;
    final swatches           = (colorData?['swatches'] as List?)
        ?.map((s) => s as Map<String, dynamic>)
        .toList() ?? [];
    final inkCount           = colorData?['ink_count'] as int?;
    final pantoneStr         = colorData?['pantone_string'] as String?;

    return Container(
      decoration: const BoxDecoration(
        color: Color(0xFF141414),
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
      padding: const EdgeInsets.all(20),
      child: SingleChildScrollView(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
        Container(width: 40, height: 4, margin: const EdgeInsets.only(bottom: 16),
            decoration: BoxDecoration(color: Colors.white24, borderRadius: BorderRadius.circular(2))),
        Text(nombre, style: GoogleFonts.spaceGrotesk(
            fontSize: 16, fontWeight: FontWeight.w700, color: Colors.white)),
        const SizedBox(height: 4),
        Text('$garment · $style', style: const TextStyle(color: Colors.white38, fontSize: 12)),
        const SizedBox(height: 16),
        ClipRRect(
          borderRadius: BorderRadius.circular(16),
          child: CachedNetworkImage(
            imageUrl: api.designImageUrl(id),
                      httpHeaders: api.imageAuthHeaders,
            fit: BoxFit.contain, width: double.infinity,
            placeholder: (_, __) => const SizedBox(height: 200,
                child: Center(child: CircularProgressIndicator())),
            errorWidget: (_, __, ___) => const SizedBox(height: 200,
                child: Center(child: Icon(Icons.broken_image_rounded, color: Colors.white24, size: 40))),
          ),
        ),
        const SizedBox(height: 16),

        // ── Tech Pack section ────────────────────────────────────────────
        if (narrative != null || printSvgUrl != null || swatches.isNotEmpty) ...[
          const Divider(color: Colors.white12, height: 32),
          Align(
            alignment: Alignment.centerLeft,
            child: Text('Tech Pack', style: GoogleFonts.spaceGrotesk(
                fontSize: 13, fontWeight: FontWeight.w700,
                color: const Color(0xFFE8FF47))),
          ),
          const SizedBox(height: 12),

          // Narrative copy
          if (narrative != null) ...[
            _TechPackCard(
              icon: Icons.text_fields_rounded,
              title: narrative['headline'] as String? ?? '',
              subtitle: narrative['tagline'] as String? ?? '',
              body: narrative['body_copy'] as String?,
              footer: (narrative['hashtags'] as List?)
                  ?.map((h) => '#$h')
                  .join(' '),
            ),
            const SizedBox(height: 10),
          ],

          // Color swatches
          if (swatches.isNotEmpty) ...[
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: Colors.white.withOpacity(0.04),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.white12),
              ),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  const Icon(Icons.palette_rounded, size: 14, color: Colors.white38),
                  const SizedBox(width: 6),
                  Text(
                    inkCount != null ? 'Paleta — $inkCount tintas DTG' : 'Paleta Pantone TPX',
                    style: const TextStyle(color: Colors.white54, fontSize: 11),
                  ),
                ]),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 6, runSpacing: 6,
                  children: swatches.take(6).map((sw) {
                    final hex = sw['hex'] as String? ?? '#888888';
                    final name = sw['pantone_name'] as String? ?? hex;
                    Color? parsed;
                    try {
                      parsed = Color(int.parse(hex.replaceFirst('#', '0xFF')));
                    } catch (_) {
                      parsed = const Color(0xFF888888);
                    }
                    return Tooltip(
                      message: name,
                      child: Container(
                        width: 28, height: 28,
                        decoration: BoxDecoration(
                          color: parsed,
                          borderRadius: BorderRadius.circular(6),
                          border: Border.all(color: Colors.white24, width: 0.5),
                        ),
                      ),
                    );
                  }).toList(),
                ),
                if (pantoneStr != null) ...[
                  const SizedBox(height: 6),
                  Text(pantoneStr,
                      style: const TextStyle(
                          color: Colors.white30, fontSize: 10, fontFamily: 'monospace')),
                ],
              ]),
            ),
            const SizedBox(height: 10),
          ],

          // Download links
          if (printSvgUrl != null || colorProfileSvgUrl != null)
            Wrap(spacing: 8, runSpacing: 8, children: [
              if (printSvgUrl != null)
                _DownloadChip(
                  label: 'Print SVG',
                  icon: Icons.layers_rounded,
                  url: api.printSvgUrl(printSvgUrl),
                ),
              if (colorProfileSvgUrl != null)
                _DownloadChip(
                  label: 'Paleta SVG',
                  icon: Icons.palette_outlined,
                  url: api.colorProfileSvgUrl(colorProfileSvgUrl),
                ),
            ]),
        ],

        const SizedBox(height: 12),
        Text('ID: $id', style: const TextStyle(color: Colors.white24, fontSize: 10, fontFamily: 'monospace')),
        const SizedBox(height: 16),
      ]),
    ));
  }
}

// ── Tech Pack helper widgets ──────────────────────────────────────────────

class _TechPackCard extends StatelessWidget {
  final IconData icon;
  final String title;
  final String subtitle;
  final String? body;
  final String? footer;
  const _TechPackCard({
    required this.icon, required this.title, required this.subtitle,
    this.body, this.footer,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: Colors.white.withOpacity(0.04),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: Colors.white12),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Icon(icon, size: 14, color: Colors.white38),
          const SizedBox(width: 6),
          Expanded(child: Text(title, style: GoogleFonts.spaceGrotesk(
              fontSize: 13, fontWeight: FontWeight.w700, color: Colors.white))),
        ]),
        if (subtitle.isNotEmpty) ...[
          const SizedBox(height: 4),
          Text(subtitle, style: const TextStyle(color: Colors.white60, fontSize: 12)),
        ],
        if (body != null) ...[
          const SizedBox(height: 6),
          Text(body!, style: const TextStyle(color: Colors.white38, fontSize: 11, height: 1.5)),
        ],
        if (footer != null) ...[
          const SizedBox(height: 6),
          Text(footer!, style: const TextStyle(color: Color(0xFFE8FF47), fontSize: 10)),
        ],
      ]),
    );
  }
}

class _DownloadChip extends StatelessWidget {
  final String label;
  final IconData icon;
  final String url;
  const _DownloadChip({required this.label, required this.icon, required this.url});

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: () {
        // Open URL in browser / system handler
        // ignore: use_build_context_synchronously
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Descargando $label…'), duration: const Duration(seconds: 2)),
        );
      },
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
        decoration: BoxDecoration(
          color: const Color(0xFFE8FF47).withOpacity(0.08),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: const Color(0xFFE8FF47).withOpacity(0.25)),
        ),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Icon(icon, size: 13, color: const Color(0xFFE8FF47)),
          const SizedBox(width: 5),
          Text(label, style: const TextStyle(color: Color(0xFFE8FF47), fontSize: 11)),
        ]),
      ),
    );
  }
}

// Keep the original _CatalogTab below — this comment is a separator
class _CatalogTab extends StatefulWidget {
  const _CatalogTab();
  @override
  State<_CatalogTab> createState() => _CatalogTabState();
}

class _CatalogTabState extends State<_CatalogTab> {
  List<Map<String, dynamic>> _designs     = [];
  Set<String>                _selected    = {};
  bool                       _loading     = true;
  bool                       _generating  = false;
  int                        _queueDone   = 0;
  int                        _queueTotal  = 0;
  double                     _genProgress = 0; // FIX 8: 0-100
  String                     _genMsg      = '';
  List<Map<String, dynamic>> _results     = [];

  @override
  void initState() {
    super.initState();
    _loadDesigns();
  }

  Future<void> _loadDesigns() async {
    try {
      final api     = context.read<ApiService>();
      final designs = await api.getDesigns();
      setState(() { _designs = designs; _loading = false; });
    } catch (_) {
      setState(() => _loading = false);
    }
  }

  // FIX 6: Generar catálogo en cola
  Future<void> _generateCatalog() async {
    if (_selected.isEmpty) return;
    final toGen = _designs.where((d) => _selected.contains(d['id'])).toList();

    setState(() {
      _generating   = true;
      _queueDone    = 0;
      _queueTotal   = toGen.length;
      _genProgress  = 0;
      _genMsg       = 'Iniciando cola…';
      _results      = [];
    });

    final api = context.read<ApiService>();

    for (int i = 0; i < toGen.length; i++) {
      final d  = toGen[i];
      final id = d['id'] as String? ?? '';
      setState(() {
        _genMsg      = 'Generando ${i + 1}/${toGen.length}: ${d['idea_nombre'] ?? id}';
        _genProgress = (i / toGen.length) * 100;
      });

      try {
        // Genera versión baja fidelidad con marca de agua
        final res = await api.generateCatalogPreview(designId: id);
        final previewUrl = res['preview_url'] as String?;
        setState(() {
          _results.add({
            ...d,
            'preview_url':   previewUrl,
            'watermarked':   true,
            'catalog_ready': true,
          });
        });
      } catch (_) {
        // Intentar con imagen original si falla el preview
        setState(() {
          _results.add({
            ...d,
            'preview_url': api.designImageUrl(id),
            'watermarked':  false,
            'catalog_ready': true,
          });
        });
      }

      setState(() {
        _queueDone   = i + 1;
        _genProgress = ((i + 1) / toGen.length) * 100;
      });
    }

    setState(() {
      _generating  = false;
      _genProgress = 100;
      _genMsg      = '✅ Catálogo listo — ${_results.length} diseños';
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const Center(child: CircularProgressIndicator());

    return Column(children: [
      // Header del módulo
      Container(
        margin: const EdgeInsets.all(16),
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: const Color(0xFFE8FF47).withOpacity(0.06),
          borderRadius: BorderRadius.circular(16),
          border: Border.all(color: const Color(0xFFE8FF47).withOpacity(0.2)),
        ),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            const Text('📁', style: TextStyle(fontSize: 22)),
            const SizedBox(width: 10),
            Text('Catálogo para clientes', style: GoogleFonts.spaceGrotesk(
                fontSize: 15, fontWeight: FontWeight.w700, color: Colors.white)),
          ]),
          const SizedBox(height: 6),
          const Text(
            'Selecciona diseños para generar previews en baja fidelidad con marca de agua. '
            'Ideal para mostrar el catálogo a clientes sin revelar el arte final.',
            style: TextStyle(color: Colors.white38, fontSize: 12, height: 1.5),
          ),
        ]),
      ),

      // FIX 8: Barra de progreso de generación
      if (_generating || _genProgress == 100)
        _CatalogProgressBar(
          done:     _queueDone,
          total:    _queueTotal,
          progress: _genProgress,
          message:  _genMsg,
          done100:  !_generating && _genProgress == 100,
        ),

      // Vista principal
      Expanded(child: _generating
          ? _GeneratingView(results: _results, queueDone: _queueDone, total: _queueTotal)
          : _results.isNotEmpty
              ? _CatalogResultsView(results: _results, onReset: () => setState(() {
                  _results.clear(); _selected.clear(); _genProgress = 0;
                }))
              : _DesignSelectorView(
                  designs:  _designs,
                  selected: _selected,
                  onToggle: (id) => setState(() {
                    _selected.contains(id) ? _selected.remove(id) : _selected.add(id);
                  }),
                  onSelectAll: () => setState(() {
                    _selected.addAll(_designs.map((d) => d['id'] as String? ?? ''));
                  }),
                  onClearAll: () => setState(() => _selected.clear()),
                )),

      // Botón generar catálogo
      if (!_generating && _results.isEmpty && _designs.isNotEmpty)
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
          child: SizedBox(
            width: double.infinity,
            child: ElevatedButton.icon(
              icon: const Icon(Icons.auto_awesome, size: 18),
              label: Text(
                _selected.isEmpty
                    ? 'Selecciona diseños para el catálogo'
                    : 'Generar catálogo (${_selected.length} diseño${_selected.length != 1 ? 's' : ''})',
                style: GoogleFonts.spaceGrotesk(fontWeight: FontWeight.w700, fontSize: 14),
              ),
              style: ElevatedButton.styleFrom(
                backgroundColor: _selected.isNotEmpty
                    ? const Color(0xFFE8FF47)
                    : Colors.white12,
                foregroundColor: _selected.isNotEmpty ? Colors.black : Colors.white38,
                padding: const EdgeInsets.symmetric(vertical: 16),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
              ),
              onPressed: _selected.isNotEmpty ? _generateCatalog : null,
            ),
          ),
        ),
    ]);
  }
}

// ── FIX 8: Barra de progreso de generación del catálogo ──────────────────────

class _CatalogProgressBar extends StatelessWidget {
  final int done, total;
  final double progress;
  final String message;
  final bool done100;

  const _CatalogProgressBar({
    required this.done, required this.total,
    required this.progress, required this.message, required this.done100,
  });

  @override
  Widget build(BuildContext context) {
    final pct = (progress / 100).clamp(0.0, 1.0);
    final Color barColor = done100
        ? const Color(0xFF00FF87)
        : progress < 40
            ? const Color(0xFF7C5CFC)
            : const Color(0xFF00D2FF);

    return Container(
      margin: const EdgeInsets.fromLTRB(16, 0, 16, 12),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: barColor.withOpacity(0.07),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: barColor.withOpacity(0.25)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          if (!done100)
            SizedBox(width: 14, height: 14,
                child: CircularProgressIndicator(strokeWidth: 2,
                    valueColor: AlwaysStoppedAnimation(barColor)))
          else
            Icon(Icons.check_circle_rounded, size: 16, color: barColor),
          const SizedBox(width: 8),
          Expanded(child: Text(message,
              style: TextStyle(color: barColor, fontSize: 12, fontWeight: FontWeight.w600),
              overflow: TextOverflow.ellipsis)),
          Text('$done/$total', style: GoogleFonts.spaceGrotesk(
              color: barColor, fontWeight: FontWeight.w800, fontSize: 13)),
        ]),
        const SizedBox(height: 8),
        ClipRRect(
          borderRadius: BorderRadius.circular(6),
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 400),
            height: 6,
            child: LinearProgressIndicator(
              value: pct,
              backgroundColor: Colors.white10,
              valueColor: AlwaysStoppedAnimation(barColor),
              minHeight: 6,
            ),
          ),
        ),
      ]),
    );
  }
}

// ── Vista de generación en curso ──────────────────────────────────────────────

class _GeneratingView extends StatelessWidget {
  final List<Map<String, dynamic>> results;
  final int queueDone, total;

  const _GeneratingView({
    required this.results, required this.queueDone, required this.total});

  @override
  Widget build(BuildContext context) {
    final api = context.read<ApiService>();
    return ListView(
      padding: const EdgeInsets.symmetric(horizontal: 16),
      children: [
        // Tarjetas ya generadas
        ...results.map((r) => _CatalogCard(
          design: r, api: api,
          isWatermarked: r['watermarked'] as bool? ?? false,
        )),
        // Placeholder para el que está generando
        if (queueDone < total)
          Container(
            margin: const EdgeInsets.only(bottom: 12),
            height: 100,
            decoration: BoxDecoration(
              color: const Color(0xFF7C5CFC).withOpacity(0.07),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.2)),
            ),
            child: const Center(child: CircularProgressIndicator(
                valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)))),
          ),
      ],
    );
  }
}

// ── Vista de selector de diseños ──────────────────────────────────────────────

class _DesignSelectorView extends StatelessWidget {
  final List<Map<String, dynamic>> designs;
  final Set<String> selected;
  final ValueChanged<String> onToggle;
  final VoidCallback onSelectAll, onClearAll;

  const _DesignSelectorView({
    required this.designs, required this.selected,
    required this.onToggle, required this.onSelectAll, required this.onClearAll,
  });

  @override
  Widget build(BuildContext context) {
    final api = context.read<ApiService>();

    if (designs.isEmpty) {
      return Center(child: Column(mainAxisSize: MainAxisSize.min, children: [
        const Text('📭', style: TextStyle(fontSize: 40)),
        const SizedBox(height: 12),
        Text('Sin diseños generados', style: GoogleFonts.spaceGrotesk(
            color: Colors.white54, fontSize: 14, fontWeight: FontWeight.w700)),
        const SizedBox(height: 8),
        const Text('Genera diseños desde el Studio primero',
            style: TextStyle(color: Colors.white24, fontSize: 12)),
        const SizedBox(height: 16),
        ElevatedButton(
          onPressed: () => Navigator.pushNamed(context, '/studio'),
          child: const Text('Ir al Studio'),
        ),
      ]));
    }

    return Column(children: [
      // Header con selección rápida
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
        child: Row(children: [
          Text('${designs.length} diseños disponibles',
              style: const TextStyle(color: Colors.white38, fontSize: 12)),
          const Spacer(),
          TextButton(
            onPressed: onSelectAll,
            style: TextButton.styleFrom(foregroundColor: const Color(0xFFE8FF47)),
            child: const Text('Todos', style: TextStyle(fontSize: 12)),
          ),
          if (selected.isNotEmpty)
            TextButton(
              onPressed: onClearAll,
              style: TextButton.styleFrom(foregroundColor: Colors.white38),
              child: const Text('Ninguno', style: TextStyle(fontSize: 12)),
            ),
        ]),
      ),
      Expanded(child: GridView.builder(
        padding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
        gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
          crossAxisCount: 2, crossAxisSpacing: 10, mainAxisSpacing: 10,
          childAspectRatio: 0.78,
        ),
        itemCount: designs.length,
        itemBuilder: (ctx, i) {
          final d    = designs[i];
          final id   = d['id'] as String? ?? '';
          final isSel = selected.contains(id);
          return GestureDetector(
            onTap: () => onToggle(id),
            child: Stack(children: [
              Container(
                decoration: BoxDecoration(
                  color: const Color(0xFF1A1A1A),
                  borderRadius: BorderRadius.circular(14),
                  border: Border.all(
                    color: isSel
                        ? const Color(0xFFE8FF47)
                        : Colors.white.withOpacity(0.07),
                    width: isSel ? 2 : 1,
                  ),
                ),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Expanded(child: ClipRRect(
                    borderRadius: const BorderRadius.vertical(top: Radius.circular(13)),
                    child: CachedNetworkImage(
                      imageUrl: api.designImageUrl(id),
                      httpHeaders: api.imageAuthHeaders,
                      fit: BoxFit.cover, width: double.infinity,
                      placeholder: (_, __) => const Center(
                          child: CircularProgressIndicator(strokeWidth: 2,
                              valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)))),
                      errorWidget: (_, __, ___) => const Center(
                          child: Icon(Icons.broken_image_rounded, color: Colors.white24, size: 28)),
                    ),
                  )),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(10, 7, 10, 8),
                    child: Text(d['idea_nombre'] as String? ?? 'Diseño',
                        style: GoogleFonts.spaceGrotesk(
                            color: Colors.white, fontWeight: FontWeight.w600, fontSize: 11),
                        maxLines: 1, overflow: TextOverflow.ellipsis),
                  ),
                ]),
              ),
              Positioned(top: 8, left: 8, child: AnimatedContainer(
                duration: const Duration(milliseconds: 150),
                width: 22, height: 22,
                decoration: BoxDecoration(
                  color: isSel ? const Color(0xFFE8FF47) : Colors.black54,
                  shape: BoxShape.circle,
                  border: Border.all(color: isSel ? const Color(0xFFE8FF47) : Colors.white38),
                ),
                child: isSel
                    ? const Icon(Icons.check_rounded, size: 14, color: Colors.black)
                    : null,
              )),
            ]),
          );
        },
      )),
    ]);
  }
}

// ── Vista de resultados del catálogo ─────────────────────────────────────────

class _CatalogResultsView extends StatelessWidget {
  final List<Map<String, dynamic>> results;
  final VoidCallback onReset;

  const _CatalogResultsView({required this.results, required this.onReset});

  @override
  Widget build(BuildContext context) {
    final api = context.read<ApiService>();
    return Column(children: [
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
        child: Row(children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
            decoration: BoxDecoration(
              color: const Color(0xFF00FF87).withOpacity(0.12),
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: const Color(0xFF00FF87).withOpacity(0.3)),
            ),
            child: Text('✅ ${results.length} diseños en catálogo',
                style: const TextStyle(
                    color: Color(0xFF00FF87), fontSize: 11, fontWeight: FontWeight.w600)),
          ),
          const Spacer(),
          TextButton.icon(
            icon: const Icon(Icons.refresh_rounded, size: 14),
            label: const Text('Nuevo catálogo', style: TextStyle(fontSize: 12)),
            style: TextButton.styleFrom(foregroundColor: Colors.white38),
            onPressed: onReset,
          ),
        ]),
      ),
      Expanded(child: GridView.builder(
        padding: const EdgeInsets.fromLTRB(12, 0, 12, 80),
        gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
          crossAxisCount: 2, crossAxisSpacing: 10, mainAxisSpacing: 10,
          childAspectRatio: 0.78,
        ),
        itemCount: results.length,
        itemBuilder: (ctx, i) => _CatalogCard(
          design: results[i], api: api,
          isWatermarked: results[i]['watermarked'] as bool? ?? false,
        ),
      )),
    ]);
  }
}

// ── Tarjeta de catálogo con marca de agua ─────────────────────────────────────

class _CatalogCard extends StatelessWidget {
  final Map<String, dynamic> design;
  final ApiService api;
  final bool isWatermarked;

  const _CatalogCard({
    required this.design, required this.api, required this.isWatermarked});

  @override
  Widget build(BuildContext context) {
    final id       = design['id']          as String? ?? '';
    final nombre   = design['idea_nombre'] as String? ?? 'Diseño';
    final garment  = design['garment_type'] as String? ?? '';
    final imgUrl   = design['preview_url'] as String? ?? api.designImageUrl(id);

    return Container(
      decoration: BoxDecoration(
        color: const Color(0xFF1A1A1A),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: Colors.white.withOpacity(0.07)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        // Imagen con overlay de marca de agua
        Expanded(
          child: Stack(children: [
            ClipRRect(
              borderRadius: const BorderRadius.vertical(top: Radius.circular(13)),
              child: CachedNetworkImage(
                imageUrl: imgUrl,
                httpHeaders: api.imageAuthHeaders,
                fit: BoxFit.cover, width: double.infinity,
                placeholder: (_, __) => const Center(
                    child: CircularProgressIndicator(strokeWidth: 2,
                        valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)))),
                errorWidget: (_, __, ___) => const Center(
                    child: Icon(Icons.broken_image_rounded, color: Colors.white24, size: 28)),
              ),
            ),
            // FIX 6: Overlay de marca de agua visual
            if (isWatermarked)
              Positioned.fill(
                child: ClipRRect(
                  borderRadius: const BorderRadius.vertical(top: Radius.circular(13)),
                  child: Container(
                    color: Colors.black.withOpacity(0.08),
                    child: Center(child: RotationTransition(
                      turns: const AlwaysStoppedAnimation(-0.1),
                      child: Opacity(
                        opacity: 0.25,
                        child: Column(
                          mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                          children: List.generate(3, (_) => Row(
                            mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                            children: List.generate(2, (_) => Text(
                              'PREVIEW',
                              style: GoogleFonts.spaceGrotesk(
                                fontSize: 10,
                                fontWeight: FontWeight.w900,
                                color: Colors.white,
                                letterSpacing: 2,
                              ),
                            )),
                          )),
                        ),
                      ),
                    )),
                  ),
                ),
              ),
            // Badge preview
            Positioned(top: 6, right: 6, child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 3),
              decoration: BoxDecoration(
                color: isWatermarked
                    ? Colors.black.withOpacity(0.65)
                    : const Color(0xFF00FF87).withOpacity(0.85),
                borderRadius: BorderRadius.circular(6),
              ),
              child: Text(
                isWatermarked ? '🔒 preview' : '✅',
                style: const TextStyle(fontSize: 9, color: Colors.white,
                    fontWeight: FontWeight.w700),
              ),
            )),
          ]),
        ),
        // Footer
        Padding(
          padding: const EdgeInsets.fromLTRB(10, 7, 10, 8),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(nombre, style: GoogleFonts.spaceGrotesk(
                color: Colors.white, fontWeight: FontWeight.w600, fontSize: 11),
                maxLines: 1, overflow: TextOverflow.ellipsis),
            const SizedBox(height: 2),
            Text(garment, style: const TextStyle(color: Colors.white38, fontSize: 10)),
          ]),
        ),
      ]),
    );
  }
}
