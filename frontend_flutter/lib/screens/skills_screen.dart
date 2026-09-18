// ── Skills Screen v24 ─────────────────────────────────────────────────────────
// v24: Tendencias editables (CRUD), bugs de render de estilos corregidos
//      - _TrendsTab: StatefulWidget con add/edit/delete tendencias
//      - _StyleCard: key por style_id para evitar state reuse en ListView
//      - _StyleImagePreview: soporte ref1/ref2/ref3 además de frente/reverso

import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:file_picker/file_picker.dart';
import '../services/api_service.dart';

class SkillsScreen extends StatefulWidget {
  const SkillsScreen({super.key});
  @override
  State<SkillsScreen> createState() => _SkillsScreenState();
}

class _SkillsScreenState extends State<SkillsScreen>
    with SingleTickerProviderStateMixin {
  late TabController _tabs;
  List<Map<String, dynamic>> _trends       = [];
  List<Map<String, dynamic>> _learnedStyles = [];
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    // FIX 10: Solo 2 tabs — eliminado Producción
    _tabs = TabController(length: 3, vsync: this);
    _loadData();
  }

  Future<void> _loadData() async {
    final api = context.read<ApiService>();
    try {
      final trends = await api.getTrends();
      final styles = await api.getLearnedStyles();
      setState(() {
        _trends        = trends;
        _learnedStyles = styles;
        _loading       = false;
      });
    } catch (e) {
      setState(() => _loading = false);
    }
  }

  @override
  void dispose() { _tabs.dispose(); super.dispose(); }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Skills & Tendencias'),
        bottom: TabBar(
          controller: _tabs,
          // FIX 10: Solo Tendencias y Estilos
          tabs: const [
            Tab(text: '🔥 Tendencias'),
            Tab(text: '🧠 Estilos'),
            Tab(text: '💾 Backups'),
          ],
          labelStyle: GoogleFonts.spaceGrotesk(fontWeight: FontWeight.w700),
        ),
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : TabBarView(
              controller: _tabs,
              children: [
                _TrendsTab(
                  initialTrends: _trends,
                  onReload: _loadData,
                ),
                // StyleLearnerTab maneja su propio estado local
                _StyleLearnerTab(
                  initialStyles: _learnedStyles,
                ),
                // Tab de backups de conocimiento
                const _KnowledgeBackupTab(),
              ],
            ),
    );
  }
}

// ── Trends Tab ──────────────────────────────────────────────────────────────

class _TrendsTab extends StatefulWidget {
  final List<Map<String, dynamic>> initialTrends;
  final VoidCallback onReload;
  const _TrendsTab({required this.initialTrends, required this.onReload});

  @override
  State<_TrendsTab> createState() => _TrendsTabState();
}

class _TrendsTabState extends State<_TrendsTab> {
  late List<Map<String, dynamic>> _trends;
  bool _loading = false;

  static const _colors = [
    Color(0xFFFF69B4), Color(0xFFE8FF47), Color(0xFF7C5CFC),
    Color(0xFF00D2FF), Color(0xFFFF9800), Color(0xFF8BC34A),
    Color(0xFFFF4757), Color(0xFFFFB3C6),
  ];

  @override
  void initState() {
    super.initState();
    _trends = List.from(widget.initialTrends);
  }

  @override
  void didUpdateWidget(_TrendsTab old) {
    super.didUpdateWidget(old);
    if (old.initialTrends != widget.initialTrends) {
      setState(() => _trends = List.from(widget.initialTrends));
    }
  }

  Future<void> _refresh() async {
    setState(() => _loading = true);
    try {
      final api = context.read<ApiService>();
      final trends = await api.getTrends();
      if (mounted) setState(() { _trends = trends; _loading = false; });
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _addTrend() async {
    final result = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (_) => _TrendFormSheet(existing: null),
    );
    if (result == null) return;
    setState(() => _loading = true);
    try {
      final api = context.read<ApiService>();
      await api.createTrend(
        label: result['label'] as String,
        promptSuffix: result['prompt_suffix'] as String,
        negativeSuffix: result['negative_suffix'] as String? ?? '',
        commercialScore: result['commercial_score'] as int? ?? 7,
        category: result['category'] as String? ?? 'custom',
        tags: (result['tags'] as List?)?.cast<String>() ?? [],
      );
      await _refresh();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('Error: $e'), backgroundColor: Colors.red.shade900));
        setState(() => _loading = false);
      }
    }
  }

  Future<void> _editTrend(Map<String, dynamic> trend) async {
    final result = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (_) => _TrendFormSheet(existing: trend),
    );
    if (result == null) return;
    setState(() => _loading = true);
    try {
      final api = context.read<ApiService>();
      await api.updateTrend(trend['id'] as String, result);
      await _refresh();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('Error: $e'), backgroundColor: Colors.red.shade900));
        setState(() => _loading = false);
      }
    }
  }

  Future<void> _deleteTrend(Map<String, dynamic> trend) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF1A1A1A),
        title: Text('Eliminar tendencia', style: GoogleFonts.spaceGrotesk(
            color: Colors.white, fontWeight: FontWeight.w700)),
        content: Text(
          '¿Eliminar "${trend['label']}"? Esta acción no se puede deshacer.',
          style: const TextStyle(color: Colors.white70),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Cancelar')),
          ElevatedButton(
            onPressed: () => Navigator.pop(ctx, true),
            style: ElevatedButton.styleFrom(backgroundColor: const Color(0xFFFF4757)),
            child: const Text('Eliminar'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    try {
      final api = context.read<ApiService>();
      await api.deleteTrend(trend['id'] as String);
      await _refresh();
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('Tendencia eliminada'), duration: Duration(seconds: 2)));
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text('Error: $e'), backgroundColor: Colors.red.shade900));
    }
  }

  void _useTrend(Map<String, dynamic> trend) {
    final key = trend['id'] as String? ?? trend['key'] as String? ?? '';
    Navigator.pushNamed(context, '/studio', arguments: {'trend_key': key});
  }

  @override
  Widget build(BuildContext context) {
    return Column(children: [
      // Header
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 8),
        child: Row(children: [
          Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('Tendencias de moda', style: GoogleFonts.spaceGrotesk(
                fontSize: 15, fontWeight: FontWeight.w700, color: Colors.white)),
            Text('Agrega, edita o elimina tendencias según el mercado',
                style: const TextStyle(color: Colors.white38, fontSize: 12)),
          ])),
          const SizedBox(width: 8),
          if (_loading)
            const SizedBox(width: 18, height: 18,
                child: CircularProgressIndicator(strokeWidth: 2,
                    valueColor: AlwaysStoppedAnimation(Color(0xFFFF69B4))))
          else
            IconButton(
              icon: const Icon(Icons.refresh_rounded, size: 18, color: Colors.white38),
              onPressed: _refresh,
              tooltip: 'Actualizar',
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
            ),
          const SizedBox(width: 4),
          ElevatedButton.icon(
            onPressed: _loading ? null : _addTrend,
            icon: const Icon(Icons.add_rounded, size: 18),
            label: const Text('Nueva', style: TextStyle(fontSize: 13)),
            style: ElevatedButton.styleFrom(
              backgroundColor: const Color(0xFFFF69B4),
              foregroundColor: Colors.black,
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
            ),
          ),
        ]),
      ),

      // Contador
      if (_trends.isNotEmpty)
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
          child: Row(children: [
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(
                color: const Color(0xFFFF69B4).withOpacity(0.12),
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: const Color(0xFFFF69B4).withOpacity(0.3)),
              ),
              child: Text('${_trends.length} tendencia${_trends.length != 1 ? "s" : ""}',
                  style: const TextStyle(color: Color(0xFFFF69B4), fontSize: 11,
                      fontWeight: FontWeight.w600)),
            ),
          ]),
        ),

      Expanded(child: _loading && _trends.isEmpty
          ? const Center(child: CircularProgressIndicator(
              valueColor: AlwaysStoppedAnimation(Color(0xFFFF69B4))))
          : ListView.builder(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
              itemCount: _trends.length,
              itemBuilder: (ctx, i) {
                final t = _trends[i];
                final color = _colors[i % _colors.length];
                final score = t['commercial_score'] as int? ?? 5;
                final isBuiltin = t['builtin'] as bool? ?? false;
                final category = t['category'] as String? ?? '';
                return Container(
                  key: ValueKey(t['id'] ?? i),
                  margin: const EdgeInsets.only(bottom: 12),
                  decoration: BoxDecoration(
                    color: color.withOpacity(0.07),
                    borderRadius: BorderRadius.circular(16),
                    border: Border.all(color: color.withOpacity(0.25)),
                  ),
                  child: Padding(
                    padding: const EdgeInsets.all(16),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      // Header row
                      Row(children: [
                        Expanded(child: Text(t['label'] ?? '', style: GoogleFonts.spaceGrotesk(
                            fontWeight: FontWeight.w700, color: Colors.white, fontSize: 15))),
                        // Score badge
                        Container(
                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                          decoration: BoxDecoration(
                              color: color, borderRadius: BorderRadius.circular(16)),
                          child: Text('$score/10', style: GoogleFonts.spaceGrotesk(
                              color: Colors.black, fontWeight: FontWeight.w800, fontSize: 11)),
                        ),
                        const SizedBox(width: 8),
                        // Builtin badge
                        if (isBuiltin)
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                            decoration: BoxDecoration(
                              color: Colors.white.withOpacity(0.06),
                              borderRadius: BorderRadius.circular(6),
                              border: Border.all(color: Colors.white12),
                            ),
                            child: const Text('built-in',
                                style: TextStyle(color: Colors.white38, fontSize: 9,
                                    fontWeight: FontWeight.w600)),
                          ),
                      ]),
                      if (category.isNotEmpty && category != 'custom') ...[
                        const SizedBox(height: 4),
                        Text(category, style: TextStyle(
                            color: color.withOpacity(0.7), fontSize: 10,
                            fontWeight: FontWeight.w600)),
                      ],
                      const SizedBox(height: 8),
                      Text(t['prompt_suffix'] ?? '',
                          style: const TextStyle(color: Colors.white54, fontSize: 12, height: 1.4),
                          maxLines: 2, overflow: TextOverflow.ellipsis),
                      const SizedBox(height: 12),
                      // Action row
                      Row(children: [
                        OutlinedButton.icon(
                          icon: const Icon(Icons.delete_outline_rounded, size: 13,
                              color: Color(0xFFFF4757)),
                          label: const Text('Eliminar',
                              style: TextStyle(fontSize: 11, color: Color(0xFFFF4757))),
                          style: OutlinedButton.styleFrom(
                            side: const BorderSide(color: Color(0xFFFF4757), width: 0.8),
                            padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 10),
                            minimumSize: Size.zero,
                            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                          ),
                          onPressed: () => _deleteTrend(t),
                        ),
                        const SizedBox(width: 6),
                        OutlinedButton.icon(
                          icon: const Icon(Icons.edit_rounded, size: 13, color: Colors.white54),
                          label: const Text('Editar',
                              style: TextStyle(fontSize: 11, color: Colors.white54)),
                          style: OutlinedButton.styleFrom(
                            side: const BorderSide(color: Colors.white12),
                            padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 10),
                            minimumSize: Size.zero,
                            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                          ),
                          onPressed: () => _editTrend(t),
                        ),
                        const Spacer(),
                        ElevatedButton(
                          onPressed: () => _useTrend(t),
                          style: ElevatedButton.styleFrom(
                            backgroundColor: color, foregroundColor: Colors.black,
                            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                            minimumSize: Size.zero,
                            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                          ),
                          child: const Text('Usar', style: TextStyle(
                              fontSize: 12, fontWeight: FontWeight.w700)),
                        ),
                      ]),
                    ]),
                  ),
                );
              },
            )),
    ]);
  }
}

// ── Trend Form Sheet — crear/editar tendencia ─────────────────────────────────

class _TrendFormSheet extends StatefulWidget {
  final Map<String, dynamic>? existing;
  const _TrendFormSheet({this.existing});

  @override
  State<_TrendFormSheet> createState() => _TrendFormSheetState();
}

class _TrendFormSheetState extends State<_TrendFormSheet> {
  late TextEditingController _labelCtrl;
  late TextEditingController _promptCtrl;
  late TextEditingController _negativeCtrl;
  late TextEditingController _categoryCtrl;
  late TextEditingController _tagsCtrl;
  int _score = 7;

  bool get _isEdit => widget.existing != null;

  @override
  void initState() {
    super.initState();
    final e = widget.existing;
    _labelCtrl    = TextEditingController(text: e?['label'] as String? ?? '');
    _promptCtrl   = TextEditingController(text: e?['prompt_suffix'] as String? ?? '');
    _negativeCtrl = TextEditingController(text: e?['negative_suffix'] as String? ?? '');
    _categoryCtrl = TextEditingController(text: e?['category'] as String? ?? 'custom');
    final tags    = (e?['tags'] as List?)?.cast<String>() ?? <String>[];
    _tagsCtrl     = TextEditingController(text: tags.join(', '));
    _score        = e?['commercial_score'] as int? ?? 7;
  }

  @override
  void dispose() {
    _labelCtrl.dispose(); _promptCtrl.dispose(); _negativeCtrl.dispose();
    _categoryCtrl.dispose(); _tagsCtrl.dispose();
    super.dispose();
  }

  bool get _canSave =>
      _labelCtrl.text.trim().isNotEmpty && _promptCtrl.text.trim().isNotEmpty;

  void _submit() {
    if (!_canSave) return;
    final tags = _tagsCtrl.text.split(',')
        .map((s) => s.trim()).where((s) => s.isNotEmpty).toList();
    Navigator.pop(context, {
      'label': _labelCtrl.text.trim(),
      'prompt_suffix': _promptCtrl.text.trim(),
      'negative_suffix': _negativeCtrl.text.trim(),
      'commercial_score': _score,
      'category': _categoryCtrl.text.trim().isEmpty ? 'custom' : _categoryCtrl.text.trim(),
      'tags': tags,
    });
  }

  InputDecoration _fieldDeco(String label, {String hint = ''}) => InputDecoration(
    labelText: label,
    hintText: hint,
    labelStyle: const TextStyle(color: Colors.white38),
    hintStyle: const TextStyle(color: Colors.white24),
    filled: true,
    fillColor: Colors.white.withOpacity(0.05),
    border: OutlineInputBorder(borderRadius: BorderRadius.circular(12),
        borderSide: const BorderSide(color: Colors.white12)),
    enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(12),
        borderSide: const BorderSide(color: Colors.white12)),
    focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(12),
        borderSide: const BorderSide(color: Color(0xFFFF69B4))),
  );

  @override
  Widget build(BuildContext context) {
    final vp = MediaQuery.of(context).viewInsets.bottom;
    return Container(
      margin: EdgeInsets.only(bottom: vp),
      decoration: const BoxDecoration(
        color: Color(0xFF141414),
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
      child: SingleChildScrollView(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Container(
            margin: const EdgeInsets.only(top: 12),
            width: 40, height: 4,
            decoration: BoxDecoration(color: Colors.white24,
                borderRadius: BorderRadius.circular(2)),
          ),
          const SizedBox(height: 16),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 20),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(_isEdit ? 'Editar tendencia' : 'Nueva tendencia',
                  style: GoogleFonts.spaceGrotesk(
                      fontSize: 18, fontWeight: FontWeight.w800, color: Colors.white)),
              const SizedBox(height: 4),
              Text('Define el estilo visual, los prompts y el score comercial.',
                  style: const TextStyle(color: Colors.white38, fontSize: 12)),
              const SizedBox(height: 20),

              // Label
              TextField(
                controller: _labelCtrl,
                onChanged: (_) => setState(() {}),
                style: GoogleFonts.spaceGrotesk(color: Colors.white),
                decoration: _fieldDeco('Nombre de la tendencia', hint: 'Ej: Y2K Revival'),
              ),
              const SizedBox(height: 12),

              // Category
              TextField(
                controller: _categoryCtrl,
                style: GoogleFonts.spaceGrotesk(color: Colors.white),
                decoration: _fieldDeco('Categoría', hint: 'streetwear, vintage, editorial…'),
              ),
              const SizedBox(height: 12),

              // Prompt suffix
              TextField(
                controller: _promptCtrl,
                onChanged: (_) => setState(() {}),
                style: GoogleFonts.spaceGrotesk(color: Colors.white, fontSize: 13),
                maxLines: 3,
                decoration: _fieldDeco('Prompt suffix (inglés)',
                    hint: 'Keywords para Flux: Y2K aesthetic, chrome metallic, butterfly motifs…'),
              ),
              const SizedBox(height: 12),

              // Negative suffix
              TextField(
                controller: _negativeCtrl,
                style: GoogleFonts.spaceGrotesk(color: Colors.white, fontSize: 13),
                maxLines: 2,
                decoration: _fieldDeco('Negative suffix',
                    hint: 'Lo que quieres evitar: vintage, rustic, muted tones…'),
              ),
              const SizedBox(height: 12),

              // Tags
              TextField(
                controller: _tagsCtrl,
                style: GoogleFonts.spaceGrotesk(color: Colors.white, fontSize: 13),
                decoration: _fieldDeco('Tags (separados por coma)',
                    hint: 'nostalgia, chrome, 2000s, streetwear'),
              ),
              const SizedBox(height: 16),

              // Score slider
              Row(children: [
                Text('SCORE COMERCIAL', style: GoogleFonts.spaceGrotesk(
                    fontSize: 10, color: Colors.white38, letterSpacing: 1.5,
                    fontWeight: FontWeight.w700)),
                const Spacer(),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                  decoration: BoxDecoration(
                    color: const Color(0xFFFF69B4).withOpacity(0.15),
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: const Color(0xFFFF69B4).withOpacity(0.4)),
                  ),
                  child: Text('$_score / 10', style: const TextStyle(
                      color: Color(0xFFFF69B4), fontWeight: FontWeight.w700, fontSize: 13)),
                ),
              ]),
              const SizedBox(height: 8),
              SliderTheme(
                data: SliderTheme.of(context).copyWith(
                  activeTrackColor: const Color(0xFFFF69B4),
                  thumbColor: const Color(0xFFFF69B4),
                  inactiveTrackColor: Colors.white12,
                  overlayColor: const Color(0xFFFF69B4).withOpacity(0.2),
                ),
                child: Slider(
                  value: _score.toDouble(),
                  min: 1, max: 10, divisions: 9,
                  onChanged: (v) => setState(() => _score = v.round()),
                ),
              ),
              const SizedBox(height: 20),

              // Botón guardar
              SizedBox(
                width: double.infinity,
                child: ElevatedButton(
                  onPressed: _canSave ? _submit : null,
                  style: ElevatedButton.styleFrom(
                    backgroundColor: _canSave ? const Color(0xFFFF69B4) : Colors.white12,
                    foregroundColor: _canSave ? Colors.black : Colors.white38,
                    padding: const EdgeInsets.symmetric(vertical: 14),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                  ),
                  child: Text(_isEdit ? 'Guardar cambios' : 'Crear tendencia',
                      style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700)),
                ),
              ),
              const SizedBox(height: 24),
            ]),
          ),
        ]),
      ),
    );
  }
}

// ── Style Learner Tab — FIX 9 ─────────────────────────────────────────────────
// Maneja su propia lista local de estilos para que el setState funcione
// correctamente después de agregar un estilo nuevo.

class _StyleLearnerTab extends StatefulWidget {
  final List<Map<String, dynamic>> initialStyles;
  const _StyleLearnerTab({required this.initialStyles});

  @override
  State<_StyleLearnerTab> createState() => _StyleLearnerTabState();
}

class _StyleLearnerTabState extends State<_StyleLearnerTab> {
  // Lista local — se actualiza al agregar/refrescar sin depender del padre
  late List<Map<String, dynamic>> _styles;
  bool _learning  = false;
  bool _refreshing = false;

  @override
  void initState() {
    super.initState();
    _styles = List.from(widget.initialStyles);
    // Siempre hacer un fetch fresco al entrar al tab
    WidgetsBinding.instance.addPostFrameCallback((_) => _refreshStyles());
  }

  // Refresca la lista desde la API directamente
  Future<void> _refreshStyles() async {
    if (!mounted) return;
    setState(() => _refreshing = true);
    try {
      final api    = context.read<ApiService>();
      final styles = await api.getLearnedStyles();
      if (mounted) setState(() { _styles = styles; _refreshing = false; });
    } catch (_) {
      if (mounted) setState(() => _refreshing = false);
    }
  }

  Future<void> _learnNewStyle() async {
    await showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (ctx) => _LearnStyleSheet(
        onSubmit: (name, garment, front, back) async {
          Navigator.pop(ctx);
          // _doLearn maneja el refresh internamente
          await _doLearn(name, garment, front, back);
        },
      ),
    );
  }

  Future<Map<String, dynamic>?> _doLearn(
    String name,
    String garmentType,
    Map<String, dynamic>? front,
    Map<String, dynamic>? back,
  ) async {
    if (front == null) return null;
    setState(() => _learning = true);
    try {
      final api    = context.read<ApiService>();
      final result = await api.learnStyle(
        name:          name,
        garmentType:   garmentType,
        frontBytes:    front?['bytes'] as List<int>?,
        frontFilename: front?['filename'] as String?,
        backBytes:     back?['bytes'] as List<int>?,
        backFilename:  back?['filename'] as String?,
      );

      // Verificar que la respuesta contiene style_id (éxito real)
      if (result['style_id'] == null && result['error'] != null) {
        throw Exception(result['error'] ?? 'Error desconocido del servidor');
      }

      if (mounted) {
        final sides = (result['sides_uploaded'] as List?)?.join(' + ') ?? '';
        final msg   = result['message'] ?? '✅ Estilo aprendido';
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('🧠 $msg${sides.isNotEmpty ? " ($sides)" : ""}'),
          backgroundColor: const Color(0xFF7C5CFC),
          duration: const Duration(seconds: 4),
        ));
        // Refrescar la lista aquí, dentro del contexto correcto
        await _refreshStyles();
      }
      return result;
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('Error al guardar estilo: $e'),
          backgroundColor: Colors.red.shade900,
          duration: const Duration(seconds: 5),
        ));
      }
      return null;
    } finally {
      if (mounted) setState(() => _learning = false);
    }
  }

  Future<void> _deleteStyle(String styleId) async {
    try {
      final api = context.read<ApiService>();
      await api.deleteLearnedStyle(styleId);
      await _refreshStyles();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('Error al eliminar: $e'),
          backgroundColor: Colors.red.shade900,
        ));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(children: [
      // Header + botón añadir
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 8),
        child: Row(children: [
          Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('Estilos aprendidos', style: GoogleFonts.spaceGrotesk(
                fontSize: 15, fontWeight: FontWeight.w700, color: Colors.white)),
            Text('Sube frente y reverso de tus diseños — ambas caras son requeridas',
                style: const TextStyle(color: Colors.white38, fontSize: 12)),
          ])),
          const SizedBox(width: 8),
          // Botón refrescar
          if (_refreshing)
            const SizedBox(width: 18, height: 18,
                child: CircularProgressIndicator(strokeWidth: 2,
                    valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC))))
          else
            IconButton(
              icon: const Icon(Icons.refresh_rounded, size: 18, color: Colors.white38),
              onPressed: _refreshStyles,
              tooltip: 'Actualizar lista',
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
            ),
          const SizedBox(width: 4),
          ElevatedButton.icon(
            onPressed: (_learning || _refreshing) ? null : _learnNewStyle,
            icon: _learning
                ? const SizedBox(width: 16, height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2, color: Colors.black))
                : const Icon(Icons.add_photo_alternate_rounded, size: 18),
            label: Text(_learning ? 'Analizando…' : 'Nuevo estilo',
                style: const TextStyle(fontSize: 13)),
            style: ElevatedButton.styleFrom(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
            ),
          ),
        ]),
      ),

      // Contador de estilos
      if (_styles.isNotEmpty)
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
          child: Row(children: [
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(
                color: const Color(0xFF7C5CFC).withOpacity(0.12),
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.3)),
              ),
              child: Text(
                '${_styles.length} estilo${_styles.length != 1 ? 's' : ''} registrado${_styles.length != 1 ? 's' : ''}',
                style: const TextStyle(
                    color: Color(0xFF7C5CFC), fontSize: 11, fontWeight: FontWeight.w600)),
            ),
          ]),
        ),

      // Lista local de estilos
      if (_styles.isEmpty && !_refreshing)
        Expanded(child: _EmptyStylesHint(onTap: _learning ? null : _learnNewStyle))
      else if (_refreshing && _styles.isEmpty)
        const Expanded(child: Center(child: CircularProgressIndicator(
            valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)))))
      // FIX 5: Eliminado ColoredBox(transparent) que interfería con el layout
      // del Expanded — el ListView ya maneja su propio fondo.
      else
        Expanded(child: ListView.builder(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
          itemCount: _styles.length,
          // FIX v24-CARD-KEY: key por style_id evita que Flutter reutilice
          // el widget state de _StyleCard cuando el índice coincide pero el
          // estilo es diferente (tras eliminar/reordenar). Sin esta key,
          // _showImages de la card N queda pegado al slot N aunque cambie el estilo.
          itemBuilder: (ctx, i) => _StyleCard(
            key: ValueKey(_styles[i]['id'] ?? i),
            style: _styles[i],
            onUse: () => Navigator.pushNamed(context, '/studio',
                arguments: {'learned_style_id': _styles[i]['id']}),
            onDelete: () => _deleteStyle(_styles[i]['id'] as String? ?? ''),
          ),
        )),
    ]);
  }
}

// ── Empty hint ────────────────────────────────────────────────────────────────

class _EmptyStylesHint extends StatelessWidget {
  final VoidCallback? onTap;
  const _EmptyStylesHint({this.onTap});

  @override
  Widget build(BuildContext context) {
    return Center(child: Padding(
      padding: const EdgeInsets.symmetric(horizontal: 40),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        const Text('🧠', style: TextStyle(fontSize: 52)),
        const SizedBox(height: 16),
        Text('Sin estilos aprendidos', style: GoogleFonts.spaceGrotesk(
            color: Colors.white70, fontSize: 16, fontWeight: FontWeight.w700)),
        const SizedBox(height: 10),
        const Text(
          'Sube fotos de tus diseños — frente y reverso — '
          'y el bot aprenderá tu estilo único.',
          style: TextStyle(color: Colors.white38, fontSize: 13, height: 1.5),
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 24),
        if (onTap != null) GestureDetector(
          onTap: onTap,
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 14),
            decoration: BoxDecoration(
              color: const Color(0xFF7C5CFC).withOpacity(0.15),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.4)),
            ),
            child: Row(mainAxisSize: MainAxisSize.min, children: [
              const Text('👕', style: TextStyle(fontSize: 20)),
              const SizedBox(width: 10),
              Text('Subir primer diseño', style: GoogleFonts.spaceGrotesk(
                  color: const Color(0xFF7C5CFC), fontWeight: FontWeight.w700)),
            ]),
          ),
        ),
      ]),
    ));
  }
}

// ── Style Card — FIX 9: Muestra miniaturas de imágenes subidas ────────────────

class _StyleCard extends StatefulWidget {
  final Map<String, dynamic> style;
  final VoidCallback onUse;
  final VoidCallback onDelete;
  const _StyleCard({super.key, required this.style, required this.onUse, required this.onDelete});

  @override
  State<_StyleCard> createState() => _StyleCardState();
}

class _StyleCardState extends State<_StyleCard> {
  bool _showImages = false;

  static const _garmentIcons = {
    'tshirt':     '👕', 'hoodie':     '🧥',
    'totebag':    '👜', 'cap':        '🧢',
    'longsleeve': '👔', 'poster':     '🖼️',
  };

  @override
  Widget build(BuildContext context) {
    final api       = context.read<ApiService>();
    final sides     = (widget.style['sides'] as List?)?.cast<String>() ?? [];
    final colors    = (widget.style['key_colors'] as List?)?.cast<String>() ?? [];
    final garment   = widget.style['garment_type'] as String? ?? 'tshirt';
    final garIcon   = _garmentIcons[garment] ?? '👕';
    final hasFront  = sides.contains('frente');
    final hasBack   = sides.contains('reverso');
    // FIX v24-REFS: también detectar imágenes libres (ref1/ref2/ref3)
    final refSides  = sides.where((s) => s.startsWith('ref')).toList();
    final styleId   = widget.style['id'] as String? ?? '';
    final createdAt = widget.style['created_at'] as String?;
    String? dateStr;
    if (createdAt != null) {
      try {
        final dt = DateTime.parse(createdAt);
        dateStr = '${dt.day}/${dt.month}/${dt.year}';
      } catch (_) {}
    }

    // FIX STYLE-BUG-1: Usar isNotEmpty para cubrir strings vacíos (""), no solo null.
    // El operador ?? solo actúa en null — si el backend retorna name="" el fallback
    // no se aplicaba y Text("") renderizaba invisible, ocultando toda la cabecera.
    final styleName = (widget.style['name'] as String? ?? '').isNotEmpty
        ? widget.style['name'] as String
        : 'Estilo sin nombre';
    final styleDescription = (widget.style['description'] as String? ?? '').isNotEmpty
        ? widget.style['description'] as String
        : null;

    return Container(
      margin: const EdgeInsets.only(bottom: 16),
      decoration: BoxDecoration(
        color: const Color(0xFF1A1A1A),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.25)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [

        Padding(
          padding: const EdgeInsets.all(14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            // Header
            Row(children: [
              // FIX STYLE-BUG-2: Aumentar opacidad del box a 0.25 para que sea
              // visible incluso cuando el nombre es vacío y el emoji no renderiza.
              Container(
                width: 44, height: 44,
                decoration: BoxDecoration(
                  color: const Color(0xFF7C5CFC).withOpacity(0.25),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.4)),
                ),
                child: Center(child: Text(garIcon, style: const TextStyle(fontSize: 22))),
              ),
              const SizedBox(width: 12),
              Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                // FIX STYLE-BUG-1: Usar styleName calculado arriba (nunca vacío)
                Text(styleName, style: GoogleFonts.spaceGrotesk(
                    fontWeight: FontWeight.w700, fontSize: 14, color: Colors.white)),
                // FIX STYLE-BUG-3: Solo renderizar Text de description si no está vacío,
                // evitando un widget invisible que podía confundir el layout.
                if (styleDescription != null)
                  Text(styleDescription,
                      style: const TextStyle(color: Colors.white54, fontSize: 12),
                      maxLines: 2, overflow: TextOverflow.ellipsis),
              ])),
            ]),
            const SizedBox(height: 12),

            // Badges lados + colores
            Row(children: [
              _SideBadge(label: 'Frente', active: hasFront),
              const SizedBox(width: 6),
              _SideBadge(label: 'Reverso', active: hasBack),
              const SizedBox(width: 10),
              ...colors.take(4).map((hex) {
                Color c;
                try { c = Color(int.parse('FF${hex.replaceAll('#', '')}', radix: 16)); }
                catch (_) { c = Colors.grey; }
                return Tooltip(message: hex, child: Container(
                  width: 14, height: 14,
                  margin: const EdgeInsets.only(right: 4),
                  decoration: BoxDecoration(
                    color: c, shape: BoxShape.circle,
                    border: Border.all(color: Colors.white12),
                  ),
                ));
              }),
              const Spacer(),
              if (dateStr != null)
                Text(dateStr,
                    style: const TextStyle(color: Colors.white24, fontSize: 10)),
            ]),

            if ((widget.style['commercial_appeal'] as String?)?.isNotEmpty == true) ...[
              const SizedBox(height: 8),
              Text('🎯 ${widget.style['commercial_appeal']}',
                  style: const TextStyle(color: Colors.white38, fontSize: 11),
                  maxLines: 1, overflow: TextOverflow.ellipsis),
            ],

            // FIX 9: Botón para mostrar/ocultar imágenes del historial
            // FIX v24: Mostrar botón también para imágenes de referencia libre
            if (hasFront || hasBack || refSides.isNotEmpty) ...[
              const SizedBox(height: 10),
              GestureDetector(
                onTap: () => setState(() => _showImages = !_showImages),
                child: Row(children: [
                  Icon(_showImages ? Icons.visibility_off_rounded : Icons.visibility_rounded,
                      size: 14, color: const Color(0xFF7C5CFC)),
                  const SizedBox(width: 6),
                  Text(_showImages ? 'Ocultar imágenes subidas' : 'Ver imágenes subidas',
                      style: GoogleFonts.spaceGrotesk(
                          color: const Color(0xFF7C5CFC), fontSize: 12,
                          fontWeight: FontWeight.w600)),
                ]),
              ),
            ],
          ]),
        ),

        // FIX 9: Panel de imágenes subidas (frente / reverso)
        AnimatedSize(
          duration: const Duration(milliseconds: 250),
          curve: Curves.easeInOut,
          child: _showImages && (hasFront || hasBack || refSides.isNotEmpty)
              ? Padding(
                  padding: const EdgeInsets.fromLTRB(14, 0, 14, 14),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const Divider(color: Colors.white10, height: 1),
                    const SizedBox(height: 12),
                    Text('IMÁGENES DEL DISEÑO',
                        style: GoogleFonts.spaceGrotesk(
                            fontSize: 10, color: Colors.white38,
                            letterSpacing: 1.5, fontWeight: FontWeight.w700)),
                    const SizedBox(height: 10),
                    Row(children: [
                      if (hasFront)
                        Expanded(child: _StyleImagePreview(
                          label: 'Frente',
                          imageUrl: '${api.imageBaseUrl.replaceAll(RegExp(r'/+$'), '')}/api/skills/styles/$styleId/image/frente',
                        )),
                      if (hasFront && hasBack) const SizedBox(width: 12),
                      if (hasBack)
                        Expanded(child: _StyleImagePreview(
                          label: 'Reverso',
                          imageUrl: '${api.imageBaseUrl.replaceAll(RegExp(r'/+$'), '')}/api/skills/styles/$styleId/image/reverso',
                        )),
                      // FIX v24-REFS: imágenes libres (ref1/ref2/ref3) cuando no hay frente/reverso
                      if (!hasFront && !hasBack)
                        ...refSides.take(3).map((s) => Expanded(child: _StyleImagePreview(
                          label: s,
                          imageUrl: '${api.imageBaseUrl.replaceAll(RegExp(r'/+$'), '')}/api/skills/styles/$styleId/image/$s',
                        ))).toList(),
                    ]),
                  ]),
                )
              : const SizedBox.shrink(),
        ),

        // Acciones
        Padding(
          padding: const EdgeInsets.fromLTRB(14, 0, 14, 14),
          child: Row(children: [
            // Botón eliminar
            OutlinedButton.icon(
              icon: const Icon(Icons.delete_outline_rounded, size: 14, color: Color(0xFFFF4757)),
              label: const Text('Eliminar', style: TextStyle(fontSize: 12, color: Color(0xFFFF4757))),
              style: OutlinedButton.styleFrom(
                side: const BorderSide(color: Color(0xFFFF4757), width: 0.8),
                padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 12),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
              ),
              onPressed: widget.onDelete,
            ),
            const SizedBox(width: 8),
            Expanded(child: OutlinedButton.icon(
              icon: const Icon(Icons.edit_rounded, size: 14),
              label: const Text('Ver prompt', style: TextStyle(fontSize: 12)),
              style: OutlinedButton.styleFrom(
                side: const BorderSide(color: Colors.white12),
                padding: const EdgeInsets.symmetric(vertical: 8),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
              ),
              onPressed: () => _showPromptDetails(context, widget.style),
            )),
            const SizedBox(width: 8),
            Expanded(flex: 2, child: ElevatedButton.icon(
              icon: const Icon(Icons.auto_awesome, size: 14),
              label: const Text('Usar en Studio', style: TextStyle(fontSize: 12)),
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF7C5CFC),
                foregroundColor: Colors.white,
                padding: const EdgeInsets.symmetric(vertical: 8),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
              ),
              onPressed: widget.onUse,
            )),
          ]),
        ),
      ]),
    );
  }

  void _showPromptDetails(BuildContext context, Map<String, dynamic> s) {
    showDialog(context: context, builder: (ctx) => AlertDialog(
      backgroundColor: const Color(0xFF1A1A1A),
      title: Text(s['name'] ?? '', style: GoogleFonts.spaceGrotesk(fontWeight: FontWeight.w700)),
      content: SingleChildScrollView(child: Column(
        crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
          const Text('Prompt modifier:', style: TextStyle(color: Colors.white54, fontSize: 11)),
          const SizedBox(height: 4),
          Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(color: Colors.white.withOpacity(0.05),
                borderRadius: BorderRadius.circular(8)),
            child: Text(s['prompt_modifier'] ?? '',
                style: const TextStyle(color: Colors.white70, fontSize: 12, fontFamily: 'monospace')),
          ),
          const SizedBox(height: 12),
          const Text('Negative modifier:', style: TextStyle(color: Colors.white54, fontSize: 11)),
          const SizedBox(height: 4),
          Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(color: Colors.white.withOpacity(0.05),
                borderRadius: BorderRadius.circular(8)),
            child: Text(s['negative_modifier'] ?? '',
                style: const TextStyle(color: Colors.white70, fontSize: 12, fontFamily: 'monospace')),
          ),
        ],
      )),
      actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cerrar'))],
    ));
  }
}

// ── FIX 9: Preview de imagen del estilo ──────────────────────────────────────

// _StyleImagePreview: carga imagen desde backend con reintentos automáticos.
// Motivos del retry:
//   1. MinIO puede arrancar después del backend (race condition en docker-compose).
//   2. Flutter Web con Image.network no reintenta en errores 404/503 transitorios.
//   3. El cache-buster (?side=) garantiza que frente y reverso no compartan
//      el mismo ImageStream aunque tengan URLs similares.
class _StyleImagePreview extends StatefulWidget {
  final String label, imageUrl;
  const _StyleImagePreview({super.key, required this.label, required this.imageUrl});

  @override
  State<_StyleImagePreview> createState() => _StyleImagePreviewState();
}

class _StyleImagePreviewState extends State<_StyleImagePreview> {
  late String _effectiveUrl;
  int _retryCount = 0;
  static const _maxRetries = 3;

  String _buildUrl(String base, String label) {
    final sep = base.contains('?') ? '&' : '?';
    // cache-buster por lado + intento para que Flutter cree ImageStream nuevo en cada retry
    return '$base${sep}side=${Uri.encodeComponent(label)}&r=$_retryCount';
  }

  @override
  void initState() {
    super.initState();
    _effectiveUrl = _buildUrl(widget.imageUrl, widget.label);
  }

  @override
  void didUpdateWidget(_StyleImagePreview old) {
    super.didUpdateWidget(old);
    if (old.imageUrl != widget.imageUrl || old.label != widget.label) {
      setState(() {
        _retryCount = 0;
        _effectiveUrl = _buildUrl(widget.imageUrl, widget.label);
      });
    }
  }

  void _retry() {
    if (_retryCount >= _maxRetries || !mounted) return;
    // Backoff: 2s, 4s, 8s
    final delay = Duration(seconds: 2 << _retryCount);
    Future.delayed(delay, () {
      if (!mounted) return;
      setState(() {
        _retryCount++;
        _effectiveUrl = _buildUrl(widget.imageUrl, widget.label);
      });
    });
  }

  @override
  @override
  Widget build(BuildContext context) {
    // FIX: SizedBox com altura fixa como constraint raíz.
    // Antes: Container(height:220) dentro de Expanded(Row) sin altura fija
    // en el Row padre → Flutter Web no podía resolver la altura y el
    // Image.network(BoxFit.contain) con imagen no cargada colapsaba a 0x0.
    // Ahora: SizedBox da la constraint antes de que Image intente resolverse.
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        SizedBox(
          height: 220,
          width: double.infinity,
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: const Color(0xFF141414),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.2)),
            ),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(11),
              child: Image.network(
                _effectiveUrl,
                key: ValueKey(_effectiveUrl),
                // BoxFit.cover: llena el SizedBox siempre, sin colapsar a 0x0.
                // BoxFit.contain colapsaba cuando la imagen aún no tenía dimensiones.
                fit: BoxFit.cover,
                width: double.infinity,
                height: 220,
                errorBuilder: (_, __, ___) {
                  if (_retryCount < _maxRetries) {
                    _retry();
                    return const SizedBox.expand(
                      child: Center(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            SizedBox(
                              width: 20, height: 20,
                              child: CircularProgressIndicator(
                                strokeWidth: 1.5,
                                valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)),
                              ),
                            ),
                            SizedBox(height: 6),
                            Text('Cargando...',
                                style: TextStyle(color: Colors.white24, fontSize: 9)),
                          ],
                        ),
                      ),
                    );
                  }
                  return SizedBox.expand(
                    child: Center(
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Icon(Icons.image_not_supported_rounded,
                              color: Colors.white24, size: 28),
                          const SizedBox(height: 6),
                          const Text('Sin imagen',
                              style: TextStyle(color: Colors.white24, fontSize: 10)),
                          const SizedBox(height: 8),
                          GestureDetector(
                            onTap: () => setState(() {
                              _retryCount = 0;
                              _effectiveUrl = _buildUrl(widget.imageUrl, widget.label);
                            }),
                            child: const Text('Reintentar',
                                style: TextStyle(
                                    color: Color(0xFF7C5CFC), fontSize: 10,
                                    decoration: TextDecoration.underline)),
                          ),
                        ],
                      ),
                    ),
                  );
                },
                loadingBuilder: (_, child, progress) {
                  if (progress == null) return child;
                  return SizedBox.expand(
                    child: Center(
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const CircularProgressIndicator(
                              strokeWidth: 2,
                              valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC))),
                          const SizedBox(height: 6),
                          Text(widget.label,
                              style: const TextStyle(color: Colors.white38, fontSize: 9)),
                        ],
                      ),
                    ),
                  );
                },
              ),
            ),
          ),
        ),
        const SizedBox(height: 6),
        Row(children: [
          Container(
            width: 8, height: 8,
            decoration: const BoxDecoration(
                color: Color(0xFF7C5CFC), shape: BoxShape.circle),
          ),
          const SizedBox(width: 5),
          Text(widget.label, style: GoogleFonts.spaceGrotesk(
              color: Colors.white54, fontSize: 11, fontWeight: FontWeight.w600)),
        ]),
      ],
    );
  }
}

// ── Side Badge ────────────────────────────────────────────────────────────────

class _SideBadge extends StatelessWidget {
  final String label;
  final bool active;
  const _SideBadge({required this.label, required this.active});

  @override
  Widget build(BuildContext context) {
    final color = active ? const Color(0xFF7C5CFC) : Colors.white12;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: color.withOpacity(active ? 0.18 : 1),
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: active ? color.withOpacity(0.6) : Colors.white10),
      ),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Icon(active ? Icons.check_circle_outline_rounded : Icons.radio_button_unchecked_rounded,
            size: 10, color: active ? color : Colors.white24),
        const SizedBox(width: 4),
        Text(label, style: TextStyle(
            color: active ? color : Colors.white24,
            fontSize: 10, fontWeight: FontWeight.w600)),
      ]),
    );
  }
}

// ── Bottom sheet de captura frente/reverso ────────────────────────────────────

class _LearnStyleSheet extends StatefulWidget {
  final Future<void> Function(
    String name,
    String garment,
    Map<String, dynamic>? front,
    Map<String, dynamic>? back,
  ) onSubmit;

  const _LearnStyleSheet({required this.onSubmit});

  @override
  State<_LearnStyleSheet> createState() => _LearnStyleSheetState();
}

class _LearnStyleSheetState extends State<_LearnStyleSheet> {
  final _nameCtrl      = TextEditingController();
  String _garment      = 'tshirt';
  Map<String, dynamic>? _front;
  Map<String, dynamic>? _back;
  bool _submitting     = false;
  // Por defecto: una sola cara. El switch activa el reverso.
  bool _hasReverse     = false;

  static const _garments = [
    ('tshirt',     '👕', 'Camiseta'),
    ('hoodie',     '🧥', 'Hoodie'),
    ('totebag',    '👜', 'Tote bag'),
    ('cap',        '🧢', 'Gorra'),
    ('longsleeve', '👔', 'Manga larga'),
    ('poster',     '🖼️', 'Póster'),
  ];

  Future<void> _pickSide(String side) async {
    final result = await FilePicker.platform.pickFiles(type: FileType.image, withData: true);
    if (result == null || result.files.isEmpty) return;
    final file = result.files.first;
    if (file.bytes == null) return;
    final data = {'bytes': file.bytes!, 'filename': file.name};
    setState(() { side == 'front' ? _front = data : _back = data; });
  }

  void _clearSide(String side) =>
      setState(() { side == 'front' ? _front = null : _back = null; });

  void _onToggleReverse(bool val) {
    setState(() {
      _hasReverse = val;
      // Si desactiva el reverso, limpia la imagen de reverso
      if (!val) _back = null;
    });
  }

  bool get _canSubmit {
    if (_nameCtrl.text.trim().isEmpty) return false;
    if (_hasReverse) return _front != null && _back != null;
    return _front != null;
  }

  String get _submitLabel {
    if (_submitting) return 'Analizando con visión IA…';
    if (_hasReverse) {
      if (_front != null && _back != null) return 'Analizar diseño completo (frente + reverso)';
      if (_front != null) return 'Falta el reverso para continuar';
      if (_back != null)  return 'Falta el frente para continuar';
      return 'Sube frente y reverso';
    }
    return _front != null ? 'Analizar diseño' : 'Sube tu diseño';
  }

  @override
  void dispose() { _nameCtrl.dispose(); super.dispose(); }

  @override
  Widget build(BuildContext context) {
    final vp = MediaQuery.of(context).viewInsets.bottom;
    return Container(
      margin: EdgeInsets.only(bottom: vp),
      decoration: const BoxDecoration(
        color: Color(0xFF141414),
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
      child: SingleChildScrollView(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Container(
            margin: const EdgeInsets.only(top: 12),
            width: 40, height: 4,
            decoration: BoxDecoration(
                color: Colors.white24, borderRadius: BorderRadius.circular(2)),
          ),
          const SizedBox(height: 16),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 20),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('Enseñar estilo al bot', style: GoogleFonts.spaceGrotesk(
                  fontSize: 18, fontWeight: FontWeight.w800, color: Colors.white)),
              const SizedBox(height: 4),
              Text(
                _hasReverse
                    ? 'Sube el frente y el reverso de tu diseño para un análisis completo.'
                    : 'Sube la imagen de tu diseño. Activa el reverso si tiene dos caras.',
                style: const TextStyle(color: Colors.white38, fontSize: 12, height: 1.4),
              ),
              const SizedBox(height: 20),

              // Nombre
              TextField(
                controller: _nameCtrl,
                onChanged: (_) => setState(() {}),
                style: GoogleFonts.spaceGrotesk(color: Colors.white),
                decoration: InputDecoration(
                  labelText: 'Nombre del estilo',
                  hintText: 'Ej: Gothic Lineart S24',
                  labelStyle: const TextStyle(color: Colors.white38),
                  hintStyle: const TextStyle(color: Colors.white24),
                  filled: true,
                  fillColor: Colors.white.withOpacity(0.05),
                  border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(12),
                      borderSide: const BorderSide(color: Colors.white12)),
                  enabledBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(12),
                      borderSide: const BorderSide(color: Colors.white12)),
                  focusedBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(12),
                      borderSide: const BorderSide(color: Color(0xFF7C5CFC))),
                ),
              ),
              const SizedBox(height: 16),

              // Tipo de prenda
              Text('TIPO DE PRENDA', style: GoogleFonts.spaceGrotesk(
                  fontSize: 10, color: Colors.white38, letterSpacing: 1.5, fontWeight: FontWeight.w700)),
              const SizedBox(height: 8),
              SizedBox(
                height: 44,
                child: ListView(scrollDirection: Axis.horizontal, children: _garments.map((g) {
                  final sel = g.$1 == _garment;
                  return GestureDetector(
                    onTap: () => setState(() => _garment = g.$1),
                    child: AnimatedContainer(
                      duration: const Duration(milliseconds: 150),
                      margin: const EdgeInsets.only(right: 8),
                      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                      decoration: BoxDecoration(
                        color: sel
                            ? const Color(0xFF7C5CFC).withOpacity(0.2)
                            : Colors.white.withOpacity(0.05),
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(
                            color: sel
                                ? const Color(0xFF7C5CFC).withOpacity(0.7)
                                : Colors.white12),
                      ),
                      child: Row(mainAxisSize: MainAxisSize.min, children: [
                        Text(g.$2, style: const TextStyle(fontSize: 14)),
                        const SizedBox(width: 6),
                        Text(g.$3, style: TextStyle(
                            color: sel ? const Color(0xFF7C5CFC) : Colors.white54,
                            fontSize: 12, fontWeight: sel ? FontWeight.w700 : FontWeight.w400)),
                      ]),
                    ),
                  );
                }).toList()),
              ),
              const SizedBox(height: 20),

              // ── Header IMÁGENES + switch reverso ─────────────────────────
              Row(children: [
                Text('IMÁGENES DEL DISEÑO', style: GoogleFonts.spaceGrotesk(
                    fontSize: 10, color: Colors.white38, letterSpacing: 1.5,
                    fontWeight: FontWeight.w700)),
                const Spacer(),
                // Switch tiene reverso
                GestureDetector(
                  onTap: () => _onToggleReverse(!_hasReverse),
                  child: AnimatedContainer(
                    duration: const Duration(milliseconds: 200),
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                    decoration: BoxDecoration(
                      color: _hasReverse
                          ? const Color(0xFF7C5CFC).withOpacity(0.15)
                          : Colors.white.withOpacity(0.04),
                      borderRadius: BorderRadius.circular(20),
                      border: Border.all(
                        color: _hasReverse
                            ? const Color(0xFF7C5CFC).withOpacity(0.5)
                            : Colors.white12,
                      ),
                    ),
                    child: Row(mainAxisSize: MainAxisSize.min, children: [
                      Text('🔄', style: const TextStyle(fontSize: 11)),
                      const SizedBox(width: 5),
                      Text(
                        'Tiene reverso',
                        style: TextStyle(
                          color: _hasReverse
                              ? const Color(0xFF7C5CFC)
                              : Colors.white38,
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      const SizedBox(width: 6),
                      Switch(
                        value: _hasReverse,
                        onChanged: _onToggleReverse,
                        activeColor: const Color(0xFF7C5CFC),
                        materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
                      ),
                    ]),
                  ),
                ),
              ]),
              const SizedBox(height: 10),

              // ── Drop zones — animadas según switch ───────────────────────
              // FIX 2: Reemplazado AnimatedCrossFade por AnimatedSwitcher.
              // AnimatedCrossFade con Row+Expanded causaba layout en blanco porque
              // intenta interpolar entre alturas distintas y colapsa el ancho a 0
              // durante la transición cuando hay Expanded dentro del secondChild.
              // AnimatedSwitcher con SizeTransition es más robusto para este caso.
              AnimatedSwitcher(
                duration: const Duration(milliseconds: 250),
                switchInCurve: Curves.easeOut,
                switchOutCurve: Curves.easeIn,
                transitionBuilder: (child, animation) => FadeTransition(
                  opacity: animation,
                  child: SizeTransition(
                    sizeFactor: animation,
                    axisAlignment: -1,
                    child: child,
                  ),
                ),
                child: _hasReverse
                    // Dos caras — usar IntrinsicHeight + Row sin Expanded
                    ? SizedBox(
                        key: const ValueKey('two-sides'),
                        width: double.infinity,
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Flexible(child: _SideDropZone(
                              label: 'Frente', icon: '🔵', required: true,
                              file: _front,
                              onPick: () => _pickSide('front'),
                              onClear: () => _clearSide('front'),
                            )),
                            const SizedBox(width: 12),
                            Flexible(child: _SideDropZone(
                              label: 'Reverso', icon: '⚪', required: true,
                              file: _back,
                              onPick: () => _pickSide('back'),
                              onClear: () => _clearSide('back'),
                            )),
                          ],
                        ),
                      )
                    // Una sola cara — drop zone grande centrada
                    : SizedBox(
                        key: const ValueKey('one-side'),
                        width: double.infinity,
                        child: _SideDropZone(
                          label: 'Tu diseño',
                          icon: '🎨',
                          required: true,
                          file: _front,
                          onPick: () => _pickSide('front'),
                          onClear: () => _clearSide('front'),
                          tall: true,
                        ),
                      ),
              ),
              const SizedBox(height: 6),

              // Hint + badge completo
              Row(children: [
                Container(width: 6, height: 6,
                    decoration: const BoxDecoration(color: Color(0xFF7C5CFC), shape: BoxShape.circle)),
                const SizedBox(width: 6),
                Text(
                  _hasReverse
                      ? 'Frente y reverso — ambos requeridos'
                      : 'Una sola cara — activa "Tiene reverso" si aplica',
                  style: const TextStyle(color: Colors.white24, fontSize: 10),
                ),
                const Spacer(),
                if (_canSubmit)
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                    decoration: BoxDecoration(
                      color: const Color(0xFF00FF87).withOpacity(0.12),
                      borderRadius: BorderRadius.circular(6),
                      border: Border.all(color: const Color(0xFF00FF87).withOpacity(0.4)),
                    ),
                    child: Text(
                      _hasReverse ? '✓ Diseño completo' : '✓ Listo',
                      style: const TextStyle(color: Color(0xFF00FF87), fontSize: 10,
                          fontWeight: FontWeight.w700),
                    ),
                  ),
              ]),
              const SizedBox(height: 20),

              // Botón enviar
              SizedBox(
                width: double.infinity,
                child: ElevatedButton.icon(
                  icon: _submitting
                      ? const SizedBox(width: 18, height: 18,
                          child: CircularProgressIndicator(strokeWidth: 2, color: Colors.black))
                      : const Icon(Icons.psychology_rounded, size: 20),
                  label: Text(_submitLabel, style: const TextStyle(fontSize: 13)),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: _canSubmit ? const Color(0xFF7C5CFC) : Colors.white12,
                    foregroundColor: _canSubmit ? Colors.white : Colors.white38,
                    padding: const EdgeInsets.symmetric(vertical: 14),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                  ),
                  onPressed: _canSubmit && !_submitting ? () async {
                    setState(() => _submitting = true);
                    await widget.onSubmit(
                      _nameCtrl.text.trim(),
                      _garment,
                      _front,
                      _hasReverse ? _back : null,
                    );
                    setState(() => _submitting = false);
                  } : null,
                ),
              ),
              const SizedBox(height: 24),
            ]),
          ),
        ]),
      ),
    );
  }
}

// ── Drop zone individual ──────────────────────────────────────────────────────

class _SideDropZone extends StatelessWidget {
  final String label, icon;
  final bool required;
  final bool tall;
  final Map<String, dynamic>? file;
  final VoidCallback onPick, onClear;

  const _SideDropZone({
    required this.label, required this.icon,
    required this.required, required this.file,
    required this.onPick, required this.onClear,
    this.tall = false,
  });

  @override
  Widget build(BuildContext context) {
    final hasFile = file != null;
    final color   = required ? const Color(0xFF7C5CFC) : Colors.white38;
    final height  = tall ? 180.0 : 140.0;

    return GestureDetector(
      onTap: hasFile ? null : onPick,
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 200),
        height: height,
        width: double.infinity,
        decoration: BoxDecoration(
          color: hasFile ? color.withOpacity(0.12) : Colors.white.withOpacity(0.04),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(
            color: hasFile ? color.withOpacity(0.5) : Colors.white12,
            width: hasFile ? 1.5 : 1,
          ),
        ),
        child: hasFile
            ? Stack(children: [
                // Preview de imagen
                ClipRRect(
                  borderRadius: BorderRadius.circular(13),
                  child: Image.memory(
                    Uint8List.fromList(file!['bytes'] as List<int>),
                    width: double.infinity, height: double.infinity,
                    fit: BoxFit.cover,
                  ),
                ),
                // Overlay
                Positioned.fill(child: Container(
                  decoration: BoxDecoration(
                    borderRadius: BorderRadius.circular(13),
                    gradient: LinearGradient(
                      begin: Alignment.topCenter, end: Alignment.bottomCenter,
                      colors: [Colors.transparent, Colors.black.withOpacity(0.6)],
                    ),
                  ),
                )),
                // Label + clear
                Positioned(bottom: 8, left: 8, right: 8, child: Row(children: [
                  Expanded(child: Text(label, style: GoogleFonts.spaceGrotesk(
                      color: Colors.white, fontSize: 11, fontWeight: FontWeight.w700),
                      overflow: TextOverflow.ellipsis)),
                  // Nombre del archivo
                  Flexible(child: Text(
                    file!['filename'] as String? ?? '',
                    style: const TextStyle(color: Colors.white54, fontSize: 9),
                    overflow: TextOverflow.ellipsis,
                  )),
                  const SizedBox(width: 6),
                  GestureDetector(
                    onTap: onClear,
                    child: Container(
                      padding: const EdgeInsets.all(4),
                      decoration: BoxDecoration(
                          color: Colors.black54, borderRadius: BorderRadius.circular(6)),
                      child: const Icon(Icons.close_rounded, size: 12, color: Colors.white70),
                    ),
                  ),
                ])),
                // Check
                Positioned(top: 8, right: 8, child: Container(
                  width: 20, height: 20,
                  decoration: BoxDecoration(color: color, shape: BoxShape.circle),
                  child: const Icon(Icons.check_rounded, size: 12, color: Colors.white),
                )),
              ])
            : Column(mainAxisAlignment: MainAxisAlignment.center, children: [
                Text(icon, style: const TextStyle(fontSize: 24)),
                const SizedBox(height: 8),
                Text(label, style: GoogleFonts.spaceGrotesk(
                    color: color, fontSize: 13, fontWeight: FontWeight.w700)),
                const SizedBox(height: 4),
                Text(required ? 'Requerido' : 'Opcional',
                    style: TextStyle(color: color.withOpacity(0.6), fontSize: 10)),
                const SizedBox(height: 8),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                  decoration: BoxDecoration(
                    color: color.withOpacity(0.1),
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: color.withOpacity(0.3)),
                  ),
                  child: Text('Toca para subir',
                      style: TextStyle(color: color, fontSize: 10, fontWeight: FontWeight.w600)),
                ),
              ]),
      ),
    );
  }
}

// ══════════════════════════════════════════════════════════════════════════════
// _KnowledgeBackupTab — Panel de backup y restore del conocimiento aprendido
// ══════════════════════════════════════════════════════════════════════════════

class _KnowledgeBackupTab extends StatefulWidget {
  const _KnowledgeBackupTab();
  @override
  State<_KnowledgeBackupTab> createState() => _KnowledgeBackupTabState();
}

class _KnowledgeBackupTabState extends State<_KnowledgeBackupTab> {
  Map<String, dynamic>?   _status;
  List<Map<String, dynamic>> _backups = [];
  bool  _loading      = true;
  bool  _actionBusy   = false;
  String? _actionMsg;
  bool    _actionOk   = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() { _loading = true; _actionMsg = null; });
    final api = context.read<ApiService>();
    try {
      final st = await api.knowledgeStatus();
      final bk = await api.listKnowledgeBackups();
      setState(() { _status = st; _backups = bk; _loading = false; });
    } catch (e) {
      setState(() { _loading = false; _actionMsg = 'Error cargando: $e'; _actionOk = false; });
    }
  }

  Future<void> _createBackup() async {
    setState(() { _actionBusy = true; _actionMsg = null; });
    try {
      final api = context.read<ApiService>();
      final r = await api.createKnowledgeBackup();
      final b = r['backup'] ?? r;
      setState(() {
        _actionBusy = false;
        _actionOk   = true;
        _actionMsg  = '✓ Backup creado: ${b['filename']} (${((b['size_bytes'] ?? 0) / 1024).round()} KB)';
      });
      await _load();
    } catch (e) {
      setState(() { _actionBusy = false; _actionOk = false; _actionMsg = 'Error: $e'; });
    }
  }

  Future<void> _restore(String filename, String mode) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (_) => AlertDialog(
        title: const Text('¿Restaurar backup?'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('Archivo: $filename', style: const TextStyle(fontWeight: FontWeight.w600)),
            const SizedBox(height: 8),
            Text(
              mode == 'overwrite'
                  ? '⚠️ Modo SOBREESCRIBIR: reemplazará todo el conocimiento actual.'
                  : 'Modo MERGE: agrega estilos del backup sin pisar los existentes.',
            ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancelar')),
          FilledButton(onPressed: () => Navigator.pop(context, true),
              style: mode == 'overwrite'
                  ? FilledButton.styleFrom(backgroundColor: Colors.red)
                  : null,
              child: Text(mode == 'overwrite' ? 'Sobreescribir' : 'Restaurar')),
        ],
      ),
    );
    if (confirmed != true) return;

    setState(() { _actionBusy = true; _actionMsg = null; });
    try {
      final api = context.read<ApiService>();
      final r = await api.restoreKnowledgeBackup(filename: filename, mode: mode);
      final styles = r['restored_styles'] ?? 0;
      final images = r['restored_images'] ?? 0;
      final trends = r['restored_trends'] ?? 0;
      final warns  = (r['warnings'] as List?)?.join(' | ') ?? '';
      setState(() {
        _actionBusy = false;
        _actionOk   = true;
        _actionMsg  = '✓ Restore OK — $styles estilos, $images imágenes, $trends trends'
            + (warns.isNotEmpty ? '\n⚠ $warns' : '');
      });
      await _load();
    } catch (e) {
      setState(() { _actionBusy = false; _actionOk = false; _actionMsg = 'Error: $e'; });
    }
  }

  Future<void> _uploadAndRestore() async {
    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: ['zip'],
    );
    if (result == null || result.files.isEmpty) return;
    final picked = result.files.first;
    final bytes  = picked.bytes;
    if (bytes == null) {
      setState(() { _actionOk = false; _actionMsg = 'No se pudo leer el archivo'; });
      return;
    }

    final mode = await showDialog<String>(
      context: context,
      builder: (_) => AlertDialog(
        title: const Text('Subir backup externo'),
        content: const Text('¿Cómo restaurar el backup?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancelar')),
          TextButton(onPressed: () => Navigator.pop(context, 'merge'),    child: const Text('Merge')),
          FilledButton(onPressed: () => Navigator.pop(context, 'overwrite'),
              style: FilledButton.styleFrom(backgroundColor: Colors.orange),
              child: const Text('Sobreescribir')),
        ],
      ),
    );
    if (mode == null) return;

    setState(() { _actionBusy = true; _actionMsg = null; });
    try {
      final api = context.read<ApiService>();
      final r = await api.uploadAndRestoreKnowledge(
        filename: picked.name, bytes: bytes, mode: mode,
      );
      final styles = r['restored_styles'] ?? 0;
      final images = r['restored_images'] ?? 0;
      setState(() {
        _actionBusy = false;
        _actionOk   = true;
        _actionMsg  = '✓ Backup externo restaurado — $styles estilos, $images imágenes';
      });
      await _load();
    } catch (e) {
      setState(() { _actionBusy = false; _actionOk = false; _actionMsg = 'Error: $e'; });
    }
  }

  Future<void> _deleteBackup(String filename) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (_) => AlertDialog(
        title: const Text('¿Eliminar backup?'),
        content: Text(filename),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancelar')),
          TextButton(
            onPressed: () => Navigator.pop(context, true),
            style: TextButton.styleFrom(foregroundColor: Colors.red),
            child: const Text('Eliminar'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    final api = context.read<ApiService>();
    await api.deleteKnowledgeBackup(filename);
    await _load();
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;

    if (_loading) return const Center(child: CircularProgressIndicator());

    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [

          // ── Status card ──────────────────────────────────────────────
          if (_status != null) _StatusCard(status: _status!),
          const SizedBox(height: 16),

          // ── Mensaje de acción ────────────────────────────────────────
          if (_actionMsg != null)
            Container(
              margin: const EdgeInsets.only(bottom: 12),
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: _actionOk ? Colors.green.withOpacity(.12) : Colors.red.withOpacity(.12),
                borderRadius: BorderRadius.circular(10),
                border: Border.all(
                  color: _actionOk ? Colors.green : Colors.red, width: .8),
              ),
              child: Text(_actionMsg!,
                style: TextStyle(color: _actionOk ? Colors.green : Colors.red, fontSize: 13)),
            ),

          // ── Acciones principales ─────────────────────────────────────
          Text('Acciones', style: GoogleFonts.spaceGrotesk(
              fontWeight: FontWeight.w700, fontSize: 15)),
          const SizedBox(height: 8),
          _actionBusy
              ? const Center(child: Padding(
                  padding: EdgeInsets.all(16),
                  child: CircularProgressIndicator()))
              : Wrap(
                  spacing: 8, runSpacing: 8,
                  children: [
                    FilledButton.icon(
                      onPressed: _createBackup,
                      icon: const Icon(Icons.backup, size: 18),
                      label: const Text('Crear Backup'),
                    ),
                    OutlinedButton.icon(
                      onPressed: _uploadAndRestore,
                      icon: const Icon(Icons.upload_file, size: 18),
                      label: const Text('Subir & Restaurar'),
                    ),
                    OutlinedButton.icon(
                      onPressed: _load,
                      icon: const Icon(Icons.refresh, size: 18),
                      label: const Text('Actualizar'),
                    ),
                  ],
                ),

          const SizedBox(height: 24),

          // ── Lista de backups ─────────────────────────────────────────
          Row(children: [
            Text('Backups disponibles', style: GoogleFonts.spaceGrotesk(
                fontWeight: FontWeight.w700, fontSize: 15)),
            const SizedBox(width: 8),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
              decoration: BoxDecoration(
                color: cs.primary.withOpacity(.15),
                borderRadius: BorderRadius.circular(10),
              ),
              child: Text('${_backups.length}',
                style: TextStyle(color: cs.primary, fontWeight: FontWeight.w700, fontSize: 12)),
            ),
          ]),
          const SizedBox(height: 8),

          if (_backups.isEmpty)
            Container(
              padding: const EdgeInsets.all(24),
              decoration: BoxDecoration(
                color: cs.surfaceVariant.withOpacity(.4),
                borderRadius: BorderRadius.circular(12),
              ),
              child: const Center(
                child: Column(children: [
                  Icon(Icons.cloud_off, size: 40, color: Colors.grey),
                  SizedBox(height: 8),
                  Text('No hay backups aún. Crea uno ahora.',
                    style: TextStyle(color: Colors.grey)),
                ]),
              ),
            )
          else
            ...(_backups.map((b) => _BackupCard(
              backup: b,
              onRestore: (mode) => _restore(b['filename'] as String, mode),
              onDelete:  () => _deleteBackup(b['filename'] as String),
            ))),

          const SizedBox(height: 40),
        ],
      ),
    );
  }
}

// ── Status Card ──────────────────────────────────────────────────────────────
class _StatusCard extends StatelessWidget {
  final Map<String, dynamic> status;
  const _StatusCard({required this.status});

  @override
  Widget build(BuildContext context) {
    final cs       = Theme.of(context).colorScheme;
    final minio    = status['minio'] as Map<String, dynamic>? ?? {};
    final minioOk  = minio['available'] == true;
    final latest   = status['latest_backup'] as Map<String, dynamic>?;

    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        gradient: LinearGradient(
          colors: [cs.primaryContainer.withOpacity(.6), cs.surface],
          begin: Alignment.topLeft, end: Alignment.bottomRight,
        ),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: cs.primary.withOpacity(.25)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('Estado del conocimiento', style: GoogleFonts.spaceGrotesk(
              fontWeight: FontWeight.w700, fontSize: 14,
              color: cs.onPrimaryContainer)),
          const SizedBox(height: 12),
          Row(children: [
            _StatChip('📚 Estilos', '${status['learned_styles'] ?? 0}', cs.primary),
            const SizedBox(width: 8),
            _StatChip('🎨 Trends', '${status['custom_trends'] ?? 0}', Colors.orange),
            const SizedBox(width: 8),
            _StatChip('🖼️ Imágenes',
              minioOk ? '${minio['object_count'] ?? 0}' : '?',
              minioOk ? Colors.green : Colors.red),
          ]),
          if (latest != null) ...[
            const SizedBox(height: 10),
            Text('Último backup: ${(latest['filename'] as String?)?.replaceAll('bm_knowledge_', '') ?? '—'}',
              style: TextStyle(fontSize: 11, color: cs.onSurface.withOpacity(.6))),
          ],
          const SizedBox(height: 6),
          Row(children: [
            Icon(minioOk ? Icons.check_circle : Icons.warning,
              size: 14, color: minioOk ? Colors.green : Colors.orange),
            const SizedBox(width: 4),
            Text('MinIO ${minioOk ? "disponible" : "no disponible"}',
              style: TextStyle(
                fontSize: 11,
                color: minioOk ? Colors.green : Colors.orange,
                fontWeight: FontWeight.w600,
              )),
          ]),
        ],
      ),
    );
  }
}

Widget _StatChip(String label, String value, Color color) {
  return Container(
    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
    decoration: BoxDecoration(
      color: color.withOpacity(.12),
      borderRadius: BorderRadius.circular(8),
      border: Border.all(color: color.withOpacity(.3)),
    ),
    child: Column(
      children: [
        Text(value, style: TextStyle(fontWeight: FontWeight.w800, fontSize: 16, color: color)),
        Text(label, style: TextStyle(fontSize: 10, color: color.withOpacity(.8))),
      ],
    ),
  );
}

// ── Backup Card ───────────────────────────────────────────────────────────────
class _BackupCard extends StatelessWidget {
  final Map<String, dynamic> backup;
  final Function(String mode) onRestore;
  final VoidCallback onDelete;
  const _BackupCard({required this.backup, required this.onRestore, required this.onDelete});

  @override
  Widget build(BuildContext context) {
    final cs       = Theme.of(context).colorScheme;
    final filename = backup['filename'] as String? ?? '';
    final label    = backup['label'] as String? ?? 'manual';
    final styles   = backup['styles_count'] ?? 0;
    final sizeKb   = ((backup['size_bytes'] ?? 0) / 1024).round();
    final mioIncl  = backup['minio_included'] == true;
    final dateRaw  = backup['created_at'] as String? ?? backup['modified_at'] as String? ?? '';
    final date     = dateRaw.length >= 16 ? dateRaw.substring(0, 16).replaceAll('T', ' ') : dateRaw;
    final isAuto   = label == 'auto';

    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: cs.surfaceVariant.withOpacity(.35),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: cs.outline.withOpacity(.2)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(children: [
            Expanded(
              child: Text(
                filename.replaceAll('bm_knowledge_', '').replaceAll('.zip', ''),
                style: GoogleFonts.spaceGrotesk(
                    fontWeight: FontWeight.w600, fontSize: 12),
                overflow: TextOverflow.ellipsis,
              ),
            ),
            if (isAuto)
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                decoration: BoxDecoration(
                  color: Colors.blue.withOpacity(.15),
                  borderRadius: BorderRadius.circular(6),
                ),
                child: const Text('auto', style: TextStyle(fontSize: 10, color: Colors.blue)),
              ),
          ]),
          const SizedBox(height: 4),
          Row(children: [
            Text('📚 $styles estilos', style: const TextStyle(fontSize: 11)),
            const SizedBox(width: 10),
            Text('💾 ${sizeKb} KB', style: const TextStyle(fontSize: 11)),
            const SizedBox(width: 10),
            Icon(mioIncl ? Icons.image : Icons.image_not_supported,
                size: 13, color: mioIncl ? Colors.green : Colors.grey),
            const SizedBox(width: 3),
            Text(mioIncl ? 'imgs' : 'sin imgs',
                style: TextStyle(fontSize: 10,
                    color: mioIncl ? Colors.green : Colors.grey)),
          ]),
          const SizedBox(height: 2),
          Text(date, style: TextStyle(fontSize: 10, color: cs.onSurface.withOpacity(.5))),
          const SizedBox(height: 8),
          Row(children: [
            OutlinedButton.icon(
              onPressed: () => onRestore('merge'),
              icon: const Icon(Icons.merge, size: 14),
              label: const Text('Merge', style: TextStyle(fontSize: 12)),
              style: OutlinedButton.styleFrom(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                minimumSize: Size.zero,
              ),
            ),
            const SizedBox(width: 6),
            OutlinedButton.icon(
              onPressed: () => onRestore('overwrite'),
              icon: const Icon(Icons.restore, size: 14),
              label: const Text('Sobreescribir', style: TextStyle(fontSize: 12)),
              style: OutlinedButton.styleFrom(
                foregroundColor: Colors.orange,
                side: const BorderSide(color: Colors.orange),
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                minimumSize: Size.zero,
              ),
            ),
            const Spacer(),
            IconButton(
              icon: const Icon(Icons.delete_outline, size: 18, color: Colors.red),
              onPressed: onDelete,
              tooltip: 'Eliminar backup',
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
            ),
          ]),
        ],
      ),
    );
  }
}
