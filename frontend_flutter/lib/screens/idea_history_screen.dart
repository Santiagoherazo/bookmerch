// ── Idea History Screen v23 ───────────────────────────────────────────────────
// FIX 2: Historial persistente de ideas generadas en todas las sesiones
// Permite revisar ideas pasadas y reutilizarlas en nuevos diseños

import 'package:flutter/material.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:provider/provider.dart';
import '../services/session_service.dart';

class IdeaHistoryScreen extends StatefulWidget {
  const IdeaHistoryScreen({super.key});
  @override
  State<IdeaHistoryScreen> createState() => _IdeaHistoryScreenState();
}

class _IdeaHistoryScreenState extends State<IdeaHistoryScreen> {
  String _filter = '';
  String _filterType = 'todos';
  final _searchCtrl = TextEditingController();

  @override
  void dispose() { _searchCtrl.dispose(); super.dispose(); }

  @override
  Widget build(BuildContext context) {
    final session = context.watch<StudioSession>();
    final history = session.ideaHistory;

    // Obtener tipos únicos
    final types = <String>{'todos'};
    for (final i in history) {
      final t = i['tipo'] as String?;
      if (t != null && t.isNotEmpty) types.add(t);
    }

    // Filtrar
    final filtered = history.where((i) {
      final nombre = (i['nombre'] as String? ?? '').toLowerCase();
      final desc   = (i['descripcion'] as String? ?? '').toLowerCase();
      final tipo   = i['tipo'] as String? ?? '';
      final matchSearch = _filter.isEmpty ||
          nombre.contains(_filter.toLowerCase()) ||
          desc.contains(_filter.toLowerCase());
      final matchType = _filterType == 'todos' || tipo == _filterType;
      return matchSearch && matchType;
    }).toList();

    return Scaffold(
      appBar: AppBar(
        title: Text('Historial de ideas',
            style: GoogleFonts.spaceGrotesk(fontWeight: FontWeight.w700)),
        actions: [
          if (history.isNotEmpty)
            IconButton(
              icon: const Icon(Icons.delete_sweep_rounded),
              tooltip: 'Limpiar historial',
              onPressed: () => _confirmClear(context, session),
            ),
        ],
      ),
      body: Column(children: [
        // Barra de búsqueda
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 8),
          child: TextField(
            controller: _searchCtrl,
            onChanged: (v) => setState(() => _filter = v),
            style: const TextStyle(color: Colors.white, fontSize: 13),
            decoration: InputDecoration(
              hintText: 'Buscar ideas…',
              hintStyle: const TextStyle(color: Colors.white38, fontSize: 13),
              prefixIcon: const Icon(Icons.search_rounded, color: Colors.white38, size: 20),
              suffixIcon: _filter.isNotEmpty
                  ? IconButton(
                      icon: const Icon(Icons.clear_rounded, size: 16, color: Colors.white38),
                      onPressed: () {
                        _searchCtrl.clear();
                        setState(() => _filter = '');
                      })
                  : null,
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
              contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
            ),
          ),
        ),
        // Filtros por tipo
        SizedBox(
          height: 36,
          child: ListView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.symmetric(horizontal: 16),
            children: types.map((t) {
              final sel = t == _filterType;
              return GestureDetector(
                onTap: () => setState(() => _filterType = t),
                child: AnimatedContainer(
                  duration: const Duration(milliseconds: 150),
                  margin: const EdgeInsets.only(right: 8),
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
                  decoration: BoxDecoration(
                    color: sel
                        ? const Color(0xFF7C5CFC).withOpacity(0.2)
                        : Colors.white.withOpacity(0.05),
                    borderRadius: BorderRadius.circular(20),
                    border: Border.all(color: sel
                        ? const Color(0xFF7C5CFC).withOpacity(0.6)
                        : Colors.white12),
                  ),
                  child: Text(t == 'todos' ? 'Todos' : t,
                      style: TextStyle(
                        color: sel ? const Color(0xFF7C5CFC) : Colors.white54,
                        fontSize: 12,
                        fontWeight: sel ? FontWeight.w700 : FontWeight.w400,
                      )),
                ),
              );
            }).toList(),
          ),
        ),
        const SizedBox(height: 8),
        // Contador
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
          child: Row(children: [
            Text('${filtered.length} idea${filtered.length != 1 ? 's' : ''}',
                style: const TextStyle(color: Colors.white38, fontSize: 12)),
            const Spacer(),
            if (history.isNotEmpty)
              Text('Total en historial: ${history.length}',
                  style: const TextStyle(color: Colors.white24, fontSize: 11)),
          ]),
        ),
        // Lista
        Expanded(
          child: history.isEmpty
              ? _emptyState()
              : filtered.isEmpty
                  ? const Center(
                      child: Text('Sin resultados para esta búsqueda',
                          style: TextStyle(color: Colors.white38, fontSize: 13)))
                  : ListView.builder(
                      padding: const EdgeInsets.fromLTRB(16, 4, 16, 32),
                      itemCount: filtered.length,
                      itemBuilder: (ctx, i) {
                        final idea = filtered[filtered.length - 1 - i]; // más reciente primero
                        return _HistoryCard(
                          idea: idea,
                          onDelete: () {
                            final name = idea['nombre'] as String? ?? '';
                            session.removeFromHistory(name);
                          },
                          onUseInStudio: () {
                            Navigator.pushNamed(context, '/studio');
                          },
                        );
                      },
                    ),
        ),
      ]),
    );
  }

  Widget _emptyState() => Center(
    child: Padding(
      padding: const EdgeInsets.symmetric(horizontal: 40),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        const Text('📚', style: TextStyle(fontSize: 52)),
        const SizedBox(height: 16),
        Text('Sin historial todavía',
            style: GoogleFonts.spaceGrotesk(
                color: Colors.white70, fontSize: 16, fontWeight: FontWeight.w700)),
        const SizedBox(height: 10),
        const Text(
          'Las ideas que generes al analizar libros quedarán aquí guardadas para que puedas reutilizarlas en futuros diseños.',
          style: TextStyle(color: Colors.white38, fontSize: 13, height: 1.5),
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 24),
        ElevatedButton.icon(
          icon: const Icon(Icons.upload_file_rounded),
          label: const Text('Ir al Studio'),
          onPressed: () => Navigator.pushNamed(context, '/studio'),
          style: ElevatedButton.styleFrom(
            backgroundColor: const Color(0xFF7C5CFC),
            foregroundColor: Colors.white,
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          ),
        ),
      ]),
    ),
  );

  void _confirmClear(BuildContext context, StudioSession session) {
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF1A1A1A),
        title: Text('¿Limpiar historial?',
            style: GoogleFonts.spaceGrotesk(fontWeight: FontWeight.w700)),
        content: const Text(
            'Se eliminarán todas las ideas del historial. Esta acción no se puede deshacer.',
            style: TextStyle(color: Colors.white54, fontSize: 13)),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('Cancelar', style: TextStyle(color: Colors.white38)),
          ),
          ElevatedButton(
            style: ElevatedButton.styleFrom(
              backgroundColor: const Color(0xFFFF4757),
              foregroundColor: Colors.white,
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
            ),
            onPressed: () {
              session.clearHistory();
              Navigator.pop(ctx);
            },
            child: const Text('Limpiar todo'),
          ),
        ],
      ),
    );
  }
}

// ── Tarjeta de historial ──────────────────────────────────────────────────────

class _HistoryCard extends StatelessWidget {
  final Map<String, dynamic> idea;
  final VoidCallback onDelete, onUseInStudio;
  const _HistoryCard({
    required this.idea,
    required this.onDelete,
    required this.onUseInStudio,
  });

  @override
  Widget build(BuildContext context) {
    final paleta  = (idea['paleta'] as List?)?.cast<String>() ?? [];
    final source  = idea['_source_book'] as String? ?? '';
    final addedAt = idea['_added_at'] as String?;
    String? dateStr;
    if (addedAt != null) {
      try {
        final dt = DateTime.parse(addedAt);
        dateStr = '${dt.day}/${dt.month}/${dt.year}';
      } catch (_) {}
    }

    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFF1A1A1A),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.2)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        // Header
        Row(children: [
          Expanded(
            child: Text(idea['nombre'] ?? '',
                style: GoogleFonts.spaceGrotesk(
                    fontWeight: FontWeight.w700, fontSize: 14, color: Colors.white)),
          ),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
            decoration: BoxDecoration(
              color: const Color(0xFF7C5CFC).withOpacity(0.2),
              borderRadius: BorderRadius.circular(6),
            ),
            child: Text(idea['tipo'] ?? '',
                style: const TextStyle(
                    color: Color(0xFF7C5CFC), fontSize: 10, fontWeight: FontWeight.w700)),
          ),
          const SizedBox(width: 8),
          GestureDetector(
            onTap: onDelete,
            child: Container(
              padding: const EdgeInsets.all(4),
              decoration: BoxDecoration(
                color: Colors.white.withOpacity(0.04),
                borderRadius: BorderRadius.circular(6),
              ),
              child: const Icon(Icons.close_rounded, size: 14, color: Colors.white38),
            ),
          ),
        ]),
        const SizedBox(height: 6),
        Text(idea['descripcion'] ?? '',
            style: const TextStyle(color: Colors.white54, fontSize: 12),
            maxLines: 2, overflow: TextOverflow.ellipsis),
        if (paleta.isNotEmpty) ...[
          const SizedBox(height: 8),
          Row(children: [
            const Text('Paleta: ', style: TextStyle(color: Colors.white38, fontSize: 11)),
            ...paleta.take(5).map((hex) {
              Color c;
              try { c = Color(int.parse('FF${hex.replaceAll('#', '')}', radix: 16)); }
              catch (_) { c = Colors.grey; }
              return Container(
                width: 16, height: 16,
                margin: const EdgeInsets.only(right: 4),
                decoration: BoxDecoration(
                  color: c, shape: BoxShape.circle,
                  border: Border.all(color: Colors.white12),
                ),
              );
            }),
          ]),
        ],
        const SizedBox(height: 8),
        // Metadatos
        Row(children: [
          if (source.isNotEmpty) ...[
            const Icon(Icons.book_rounded, size: 11, color: Colors.white24),
            const SizedBox(width: 4),
            Expanded(child: Text(source,
                style: const TextStyle(color: Colors.white24, fontSize: 10),
                overflow: TextOverflow.ellipsis)),
          ],
          if (dateStr != null) ...[
            const SizedBox(width: 8),
            Text(dateStr,
                style: const TextStyle(color: Colors.white24, fontSize: 10)),
          ],
          const Spacer(),
          // Botón: usar en Studio
          GestureDetector(
            onTap: onUseInStudio,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(
                color: const Color(0xFF7C5CFC).withOpacity(0.1),
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.3)),
              ),
              child: Row(mainAxisSize: MainAxisSize.min, children: [
                const Icon(Icons.auto_awesome, size: 11, color: Color(0xFF7C5CFC)),
                const SizedBox(width: 4),
                Text('Usar en Studio',
                    style: GoogleFonts.spaceGrotesk(
                        color: const Color(0xFF7C5CFC),
                        fontSize: 10,
                        fontWeight: FontWeight.w600)),
              ]),
            ),
          ),
        ]),
      ]),
    );
  }
}
