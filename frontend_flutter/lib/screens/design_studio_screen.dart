// ── Design Studio Screen v26 ──────────────────────────────────────────────────
// FIX 1: Barra de carga al subir libro (onProgress correctamente conectado)
// FIX 2: Historial de ideas persistente + botón de acceso
// FIX 3: Botón "Generar idea" funciona (navegación correcta con book_id)
// FIX 4: Paginación de 5 ideas por página
// FIX 5: Persistencia completa de sesión (SharedPreferences via StudioSession)
// FIX 10: Eliminado módulo de Producción
// FIX 26a: GPU Monitor flotante — muestra modelo activo (Ollama/ComfyUI/vacío)
// FIX 26b: learnedStyleId propagado a la navegación de generación individual y cola
// FIX 26c: Orden correcto del flujo: brief → ideas → skill como estilo → generar

import 'dart:async';
import 'package:flutter/material.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:provider/provider.dart';
import 'package:file_picker/file_picker.dart';
import '../services/api_service.dart';
import '../services/session_service.dart';

class DesignStudioScreen extends StatefulWidget {
  const DesignStudioScreen({super.key});
  @override
  State<DesignStudioScreen> createState() => _DesignStudioScreenState();
}

class _DesignStudioScreenState extends State<DesignStudioScreen>
    with SingleTickerProviderStateMixin {

  // ── Selecciones ────────────────────────────────────────────────────────
  String _selectedGarment = 'tshirt';
  String _selectedStyle   = 'lineart';
  String? _selectedTrend;
  String? _learnedStyleId;
  bool _depsParsed = false;  // FIX 26c: evitar re-init en cada rebuild

  // ── Libro ──────────────────────────────────────────────────────────────
  String? _bookId;
  String? _bookFilename;
  int?    _bookBytes;

  // ── Estados de carga ───────────────────────────────────────────────────
  bool   _uploading    = false;
  double _uploadPct    = 0;      // 0..1 — FIX 1: visible correctamente
  bool   _analyzing       = false;
  bool   _setupWaiting    = false;
  String _analyzeStep     = '';
  double _analyzePercent  = 0.0;  // 0.0 – 1.0

  // ── Ideas ──────────────────────────────────────────────────────────────
  List<Map<String, dynamic>> _ideas = [];
  Set<String> _selectedIdeaNames = {};

  // ── Paginación de ideas (grupos de 5) — FIX 4 ──────────────────────────
  int  _ideasPage      = 0;
  bool _generatingMore = false;
  static const _pageSize = 5;

  // ── Selección múltiple para generar en cola — FIX 7 ───────────────────
  Set<String> _queueSelected = {};
  bool _queueMode = false;

  // ── Brief ──────────────────────────────────────────────────────────────
  final _briefController = TextEditingController();
  bool  _briefExpanded   = false;

  static const _garments = ['tshirt','hoodie','totebag','cap','poster','longsleeve'];
  static const _styles   = ['lineart','vintage','minimal','gothic','psychedelic','botanical','brutalist'];
  static const _briefSuggestions = [
    '🌑 Estética oscura y gótica',  '✨ Minimalista y elegante',
    '🔥 Streetwear agresivo 18–25', '🌸 Colores pastel y coquette',
    '📚 Académico y sofisticado',   '🤘 Rock y cultura alternativa',
    '🎨 Arte abstracto',            '💚 Ecológico y natural',
  ];

  // ── v59.2: disponibilidad real del modelo LLM ──────────────────────────
  // Antes no había forma de saber si Ollama/el modelo ya estaban listos
  // antes de intentar analizar — el usuario se enteraba con un error a
  // mitad de camino. Ahora se chequea antes de habilitar "Generar ideas"
  // y se refresca solo cada 10s mientras la pantalla esté abierta.
  bool    _ollamaChecking = true;
  bool    _ollamaOk       = false;   // Ollama responde
  bool    _modelReady     = false;   // Y el modelo configurado está descargado
  String? _ollamaError;
  String? _ollamaModelName;
  Timer?  _ollamaCheckTimer;

  Future<void> _checkOllamaReady() async {
    final api = context.read<ApiService>();
    final result = await api.pingOllama();
    if (!mounted) return;
    setState(() {
      _ollamaChecking  = false;
      _ollamaOk        = result['ok'] == true;
      _modelReady      = result['model_ready'] == true;
      _ollamaError     = result['error'] as String?;
      _ollamaModelName = result['model'] as String?;
    });
  }

  @override
  void initState() {
    super.initState();
    _checkOllamaReady();
    _ollamaCheckTimer = Timer.periodic(const Duration(seconds: 10), (_) => _checkOllamaReady());
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_depsParsed) return;  // FIX 26c: solo ejecutar una vez
    _depsParsed = true;
    final args = ModalRoute.of(context)?.settings.arguments as Map<String, dynamic>?;
    if (args != null) {
      _selectedTrend  = args['trend_key'];
      _learnedStyleId = args['learned_style_id'];
      // FIX 26c: persistir en sesión cuando viene de Skills screen
      if (_learnedStyleId != null) {
        context.read<StudioSession>().saveSelections(learnedStyleVal: _learnedStyleId);
      }
    }

    // FIX 5: Restaurar sesión desde StudioSession (ya cargado desde disco en main)
    final session = context.read<StudioSession>();
    if (session.hasBook && _bookId == null) {
      setState(() {
        _bookId            = session.bookId;
        _bookFilename      = session.bookFilename;
        _bookBytes         = session.bookBytes;
        _ideas             = List.from(session.ideas);
        _selectedIdeaNames = Set.from(session.selectedIdeaNames);
        _selectedGarment   = session.garment;
        _selectedStyle     = session.style;
        if (session.brief.isNotEmpty) _briefController.text = session.brief;
        _selectedTrend  = args?['trend_key']         ?? session.selectedTrend;
        _learnedStyleId = args?['learned_style_id']  ?? session.learnedStyleId;
      });
    }
  }

  @override
  void dispose() {
    _briefController.dispose();
    _ollamaCheckTimer?.cancel();
    super.dispose();
  }

  // ── Build ──────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    final accent = Theme.of(context).colorScheme.primary;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Design Studio'),
        actions: [
          // GPU Monitor flotante — FIX 26a
          const _GpuMonitorBadge(),
          // FIX 2: Botón historial de ideas
          IconButton(
            icon: const Icon(Icons.history_rounded),
            tooltip: 'Historial de ideas',
            onPressed: () => Navigator.pushNamed(context, '/idea-history'),
          ),
        ],
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(20),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [

          // Badges activos
          if (_selectedTrend != null) _ActiveBadge(
            icon: '🔥', label: 'Tendencia: $_selectedTrend',
            color: const Color(0xFFE8FF47),
            onClose: () => setState(() => _selectedTrend = null),
          ),
          if (_learnedStyleId != null) _ActiveBadge(
            icon: '🧠', label: 'Estilo personalizado activo',
            color: const Color(0xFF7C5CFC),
            onClose: () => setState(() => _learnedStyleId = null),
          ),

          // Sesión activa (badge persistencia) — FIX 5
          _SessionBadge(bookFilename: _bookFilename),

          // Brief
          _ClientBriefSection(
            controller:  _briefController,
            expanded:    _briefExpanded,
            suggestions: _briefSuggestions,
            onToggle:    () => setState(() => _briefExpanded = !_briefExpanded),
            onSuggestion: (s) {
              final clean = s.replaceFirst(
                  RegExp(r'^[\u{1F000}-\u{1FFFF}]|^[^\w\s]', unicode: true), '').trim();
              final cur = _briefController.text;
              _briefController.text = cur.isEmpty ? clean : '$cur, $clean';
              _briefController.selection = TextSelection.fromPosition(
                  TextPosition(offset: _briefController.text.length));
              setState(() => _briefExpanded = true);
            },
          ),
          const SizedBox(height: 20),

          // Prenda
          _SectionLabel('PRENDA'),
          const SizedBox(height: 8),
          _ChipSelector(items: _garments, selected: _selectedGarment,
              onSelect: (v) {
                setState(() => _selectedGarment = v);
                context.read<StudioSession>().saveSelections(garmentVal: v);
              },
              accent: accent),
          const SizedBox(height: 20),

          // Estilo gráfico
          _SectionLabel('ESTILO GRÁFICO'),
          const SizedBox(height: 8),
          _ChipSelector(items: _styles, selected: _selectedStyle,
              onSelect: (v) {
                setState(() => _selectedStyle = v);
                context.read<StudioSession>().saveSelections(styleVal: v);
              },
              accent: const Color(0xFFFF4757)),
          const SizedBox(height: 28),

          // Upload / Analyze — FIX 1: _uploadPct conectado correctamente
          _UploadSection(
            bookFilename: _bookFilename,
            bookBytes:    _bookBytes,
            bookId:       _bookId,
            uploading:    _uploading,
            uploadPct:    _uploadPct,
            analyzing:    _analyzing,
            analyzeStep:  _analyzeStep,
            analyzePercent: _analyzePercent,
            setupWaiting: _setupWaiting,
            hasBrief:     _briefController.text.trim().isNotEmpty,
            onUpload:     _uploadBook,
            onAnalyze:    _analyzeBook,
            ollamaChecking: _ollamaChecking,
            ollamaOk:       _ollamaOk,
            modelReady:     _modelReady,
            ollamaError:    _ollamaError,
            ollamaModelName: _ollamaModelName,
          ),

          // Ideas generadas con paginación — FIX 4
          if (_ideas.isNotEmpty) ...[
            const SizedBox(height: 32),

            // Header con modo cola — FIX 7
            _IdeasHeaderWithQueue(
              count:         _ideas.length,
              hasBrief:      _briefController.text.trim().isNotEmpty,
              currentPage:   _ideasPage,
              pageSize:      _pageSize,
              queueMode:     _queueMode,
              queueSelected: _queueSelected,
              onPageChanged: (p) => setState(() => _ideasPage = p),
              onToggleQueue: () => setState(() {
                _queueMode = !_queueMode;
                if (!_queueMode) _queueSelected.clear();
              }),
              onGenerateQueue: _generateQueue,
            ),
            const SizedBox(height: 12),

            // Página actual de ideas (5 por página)
            ...() {
              final start = _ideasPage * _pageSize;
              final end   = (start + _pageSize).clamp(0, _ideas.length);
              return _ideas.sublist(start, end).asMap().entries.map((e) {
                final globalIdx = start + e.key;
                final ideaNombre = e.value['nombre'] as String? ?? '';
                return _IdeaCard(
                  idea:           e.value,
                  index:          globalIdx,
                  bookId:         _bookId ?? '',
                  garment:        _selectedGarment,
                  style:          _selectedStyle,
                  trendKey:       _selectedTrend,
                  learnedStyleId: _learnedStyleId,
                  isSelected:     _selectedIdeaNames.contains(ideaNombre),
                  isQueued:       _queueSelected.contains(ideaNombre),
                  queueMode:      _queueMode,
                  onSelect:       () => _onIdeaSelected(e.value),
                  onQueueToggle:  () => setState(() {
                    _queueSelected.contains(ideaNombre)
                        ? _queueSelected.remove(ideaNombre)
                        : _queueSelected.add(ideaNombre);
                  }),
                );
              }).toList();
            }(),
            const SizedBox(height: 16),
            _MoreIdeasButton(
              generating: _generatingMore,
              totalIdeas: _ideas.length,
              onGenerate: _bookId != null ? _generateMoreIdeas : null,
            ),
          ],
        ]),
      ),
    );
  }

  // ── Acciones ───────────────────────────────────────────────────────────

  // FIX 1: Upload con barra de progreso real
  Future<void> _uploadBook() async {
    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom, allowedExtensions: ['pdf', 'txt'], withData: true);
    if (result == null || result.files.isEmpty) return;
    final file = result.files.first;
    if (file.bytes == null) return;

    setState(() {
      _uploading = true;
      _uploadPct = 0;
      _ideas     = [];
      _bookId    = null;
    });

    try {
      final api = context.read<ApiService>();
      final res = await api.uploadBook(
        file.bytes!,
        file.name,
        onProgress: (p) {
          if (mounted) setState(() => _uploadPct = p); // FIX 1: actualiza correctamente
        },
      );
      context.read<StudioSession>().reset();
      setState(() {
        _bookId       = res['book_id'];
        _bookFilename = file.name;
        _bookBytes    = file.bytes!.length;
        _uploading    = false;
        _uploadPct    = 0;
        _ideas        = [];
        _selectedIdeaNames = {};
      });
    } catch (e) {
      setState(() { _uploading = false; _uploadPct = 0; });
      if (mounted) _showError('Error al subir el libro: $e');
    }
  }

  // FIX 3: Analizar libro — asegura que el bookId está disponible
  Future<void> _analyzeBook() async {
    if (_bookId == null) {
      _showError('Primero sube un libro antes de generar ideas.');
      return;
    }
    setState(() {
      _analyzing      = true;
      _ideas          = [];
      _setupWaiting   = false;
      _analyzeStep    = 'Enviando a la cola…';
      _analyzePercent = 0.0;
    });
    try {
      final api   = context.read<ApiService>();
      final brief = _briefController.text.trim().isEmpty ? null : _briefController.text.trim();
      await api.analyzeBook(_bookId!, clientBrief: brief);
      await _pollUntilDone(api, _bookId!);
    } catch (e) {
      setState(() { _analyzing = false; _analyzeStep = ''; _analyzePercent = 0.0; });
      if (mounted) _showError('Error en el análisis: $e');
    }
  }

  Future<void> _pollUntilDone(ApiService api, String bookId) async {
    // Mapa status backend → (stepLabel para terminal, pct mínimo garantizado)
    // El progreso real viene del campo `progress` de la API (0-100).
    // Si la API no lo devuelve aún usamos el mínimo como piso.
    const statusMap = {
      'queued':           ('En cola — esperando GPU…',              2.0),
      'extracting':       ('Extrayendo y procesando el PDF…',       8.0),
      'analyzing':        ('Ollama analizando el contenido…',      30.0),
      'generating_ideas': ('Generando ideas de merchandising…',    62.0),
    };

    String lastStatus = '';
    // v59.3: tolerar hasta 5 fallas de red SEGUIDAS (timeouts, 5xx puntuales)
    // antes de darnos por vencidos — antes UN solo hiccup de red se mostraba
    // como si el análisis hubiera fallado, aunque siguiera corriendo bien en
    // el backend. Se resetea a 0 apenas una consulta responde con éxito.
    int consecutiveTransientFailures = 0;
    const maxConsecutiveTransientFailures = 5;

    for (int i = 0; i < 300; i++) {
      await Future.delayed(const Duration(seconds: 3));
      if (!mounted) return;

      try {
        final status     = await api.getBookStatus(bookId);
        final s          = status['status'] as String? ?? '';
        final apiPct     = (status['progress'] as num?)?.toDouble() ?? 0.0;
        final setupReady = status['setup_ready'] as bool? ?? true;

        if (s == 'error' && status['transient'] == true) {
          consecutiveTransientFailures++;
          if (consecutiveTransientFailures >= maxConsecutiveTransientFailures) {
            setState(() { _analyzing = false; _analyzeStep = ''; _analyzePercent = 0.0; });
            if (mounted) {
              _showError(
                'Se perdió la conexión con el servidor (${status['error']}). '
                'El análisis puede seguir corriendo — revisa de nuevo en un momento.',
              );
            }
            return;
          }
          continue;  // reintentar en el siguiente tick, sin tocar el estado visible
        }
        consecutiveTransientFailures = 0;

        if (s == 'done') {
          final ideas = List<Map<String, dynamic>>.from(status['ideas'] ?? []);
          setState(() {
            _ideas          = ideas;
            _analyzing      = false;
            _analyzeStep    = '';
            _analyzePercent = 1.0;
          });
          context.read<StudioSession>().saveBook(
            id: _bookId!, filename: _bookFilename ?? '',
            bytes: _bookBytes ?? 0, bookIdeas: ideas,
          );
          return;
        }

        if (s == 'error') {
          setState(() { _analyzing = false; _analyzeStep = ''; _analyzePercent = 0.0; });
          if (mounted) _showError(status['error'] ?? 'Error desconocido en el análisis');
          return;
        }

        // Setup pendiente (primera ejecución descargando modelos)
        if (!setupReady && s == 'queued') {
          setState(() { _setupWaiting = true; _analyzeStep = 'Descargando modelos IA… (primera ejecución)'; });
          continue;
        }
        setState(() => _setupWaiting = false);

        // Actualizar step y porcentaje desde el status real
        if (statusMap.containsKey(s)) {
          final entry    = statusMap[s]!;
          final minPct   = entry.$2;
          // Usar el progress real de la API si supera el mínimo del step
          final realPct  = apiPct > 0 ? apiPct.clamp(minPct, 99.0) : minPct;

          // Solo avanzar el porcentaje, nunca retroceder
          final newPct = realPct > _analyzePercent * 100 ? realPct / 100.0 : _analyzePercent;

          if (s != lastStatus) lastStatus = s;
          setState(() { _analyzeStep = entry.$1; _analyzePercent = newPct; });
        }
      } catch (_) {
        // Error de red — mantener estado actual, reintentar en el siguiente tick
      }
    }
    setState(() { _analyzing = false; _analyzeStep = ''; _setupWaiting = false; _analyzePercent = 0.0; });
    if (mounted) _showError('Timeout: análisis tardó >15 min. Verifica los servicios.');
  }

  void _onIdeaSelected(Map<String, dynamic> idea) async {
    final nombre = idea['nombre'] as String? ?? '';
    final tipo   = idea['tipo']   as String? ?? '';
    setState(() {
      if (_selectedIdeaNames.contains(nombre)) {
        _selectedIdeaNames.remove(nombre);
      } else {
        _selectedIdeaNames.add(nombre);
      }
    });
    if (!_selectedIdeaNames.contains(nombre)) return;
    final api = context.read<ApiService>();
    await api.recordIdeaSelected(nombre, tipo);
  }

  Future<void> _generateMoreIdeas() async {
    if (_bookId == null || _generatingMore) return;
    setState(() => _generatingMore = true);
    try {
      final api   = context.read<ApiService>();
      final brief = _briefController.text.trim().isEmpty ? null : _briefController.text.trim();
      await api.requestMoreIdeas(_bookId!, clientBrief: brief);
      final prevCount = _ideas.length;
      for (int i = 0; i < 120; i++) {
        await Future.delayed(const Duration(seconds: 5));
        if (!mounted) return;
        final status = await api.getBookStatus(_bookId!);
        final allIdeas = List<Map<String, dynamic>>.from(status['ideas'] ?? []);
        if (allIdeas.length > prevCount) {
          setState(() {
            _ideas      = allIdeas;
            _ideasPage  = prevCount ~/ _pageSize;
            _generatingMore = false;
          });
          // Actualizar sesión
          context.read<StudioSession>().saveBook(
            id: _bookId!,
            filename: _bookFilename ?? '',
            bytes: _bookBytes ?? 0,
            bookIdeas: allIdeas,
          );
          return;
        }
      }
    } catch (e) {
      if (mounted) _showError('Error generando más ideas: $e');
    }
    if (mounted) setState(() => _generatingMore = false);
  }

  // FIX 7: Generar cola de imágenes seleccionadas
  void _generateQueue() {
    if (_queueSelected.isEmpty) return;
    // v61-FIX (auditoría, crítico #2): antes se armaba con
    // _ideas.where(...).toList(), que preserva el ORDEN de _ideas pero
    // pierde la posición original — generate_screen.dart después usaba
    // la posición DENTRO DE LA COLA (_queueDone: 0,1,2...) como si fuera
    // el idea_index real del libro, mandando la idea equivocada al
    // backend cada vez que la selección no era un prefijo contiguo
    // (ej: elegís ideas #2, #5 y #7 → se mandaban los índices 0,1,2).
    // Ahora cada item de la cola lleva su idea_index real adjunto.
    final toGenerate = <Map<String, dynamic>>[];
    for (int i = 0; i < _ideas.length; i++) {
      if (_queueSelected.contains(_ideas[i]['nombre'])) {
        toGenerate.add({..._ideas[i], 'idea_index': i});
      }
    }
    Navigator.pushNamed(context, '/generate', arguments: {
      'queue':            toGenerate,
      'book_id':          _bookId ?? '',
      'garment':          _selectedGarment,
      'style':            _selectedStyle,
      'is_queue':         true,
      'learned_style_id': _learnedStyleId ?? '',  // FIX 26b
      'trend_key':        _selectedTrend ?? '',    // FIX: pasar tendencia a la cola
    });
  }

  void _showError(String msg) {
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(msg), backgroundColor: const Color(0xFFFF4757)));
  }
}

// ── Session Badge (FIX 5) ─────────────────────────────────────────────────────

class _SessionBadge extends StatelessWidget {
  final String? bookFilename;
  const _SessionBadge({this.bookFilename});

  @override
  Widget build(BuildContext context) {
    return Consumer<StudioSession>(
      builder: (context, session, _) {
        if (!session.sessionActive || bookFilename == null) {
          return const SizedBox.shrink();
        }
        final timeLeft = session.sessionTimeLeftString;
        final isExpiringSoon = (session.sessionTimeLeft?.inMinutes ?? 99) < 3;
        final color = isExpiringSoon
            ? const Color(0xFFFF6B35)
            : const Color(0xFF00FF87);

        return Container(
          margin: const EdgeInsets.only(bottom: 12),
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          decoration: BoxDecoration(
            color: color.withOpacity(0.07),
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: color.withOpacity(0.35)),
          ),
          child: Row(children: [
            Icon(
              isExpiringSoon ? Icons.timer_outlined : Icons.cloud_done_rounded,
              size: 14, color: color,
            ),
            const SizedBox(width: 8),
            Expanded(child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  session.sessionName.isNotEmpty
                      ? session.sessionName
                      : (bookFilename ?? ''),
                  style: TextStyle(color: color, fontSize: 11, fontWeight: FontWeight.w700),
                  overflow: TextOverflow.ellipsis,
                ),
                if (timeLeft.isNotEmpty)
                  Text(
                    isExpiringSoon ? '⚠ Expira en $timeLeft' : 'Sesión activa · $timeLeft',
                    style: TextStyle(color: color.withOpacity(0.75), fontSize: 10),
                  ),
              ],
            )),
            GestureDetector(
              onTap: () async {
                final confirm = await showDialog<bool>(
                  context: context,
                  builder: (_) => AlertDialog(
                    title: const Text('Cerrar sesión'),
                    content: const Text('¿Cerrar la sesión activa? Se perderán las ideas no guardadas.'),
                    actions: [
                      TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancelar')),
                      TextButton(onPressed: () => Navigator.pop(context, true),  child: const Text('Cerrar', style: TextStyle(color: Colors.redAccent))),
                    ],
                  ),
                );
                if (confirm == true && context.mounted) {
                  context.read<StudioSession>().endSession();
                }
              },
              child: Icon(Icons.logout_rounded, size: 16, color: color.withOpacity(0.6)),
            ),
          ]),
        );
      },
    );
  }
}

// ── Upload Section ─────────────────────────────────────────────────────────────

class _UploadSection extends StatelessWidget {
  final String? bookFilename, bookId;
  final int? bookBytes;
  final bool uploading, analyzing, hasBrief, setupWaiting;
  final double uploadPct, analyzePercent;
  final String analyzeStep;
  final VoidCallback onUpload, onAnalyze;
  final bool ollamaChecking, ollamaOk, modelReady;
  final String? ollamaError, ollamaModelName;

  const _UploadSection({
    required this.bookFilename, required this.bookId, required this.bookBytes,
    required this.uploading, required this.uploadPct,
    required this.analyzing, required this.analyzeStep,
    required this.analyzePercent,
    required this.setupWaiting, required this.hasBrief,
    required this.onUpload, required this.onAnalyze,
    required this.ollamaChecking, required this.ollamaOk, required this.modelReady,
    this.ollamaError, this.ollamaModelName,
  });

  @override
  Widget build(BuildContext context) {
    final accent = Theme.of(context).colorScheme.primary;

    // FIX 1: Mostrar barra de progreso de subida
    if (uploading) return _UploadingProgress(filename: bookFilename, pct: uploadPct);
    if (analyzing) return _AnalyzingProgress(
        step: analyzeStep, percent: analyzePercent,
        setupWaiting: setupWaiting, hasBrief: hasBrief);

    if (bookId == null) {
      return _DropZone(onUpload: onUpload);
    }

    final mb = bookBytes != null ? (bookBytes! / 1024 / 1024).toStringAsFixed(1) : '?';

    // v59.2: no dejar que el usuario dispare un análisis condenado a fallar
    // porque Ollama todavía no responde o el modelo no está descargado —
    // antes el único aviso era un error genérico a mitad de camino.
    final modelBlocked = !ollamaChecking && (!ollamaOk || !modelReady);

    return Column(children: [
      if (modelBlocked) ...[
        Container(
          width: double.infinity,
          padding: const EdgeInsets.all(14),
          margin: const EdgeInsets.only(bottom: 12),
          decoration: BoxDecoration(
            color: const Color(0xFFFF9F43).withOpacity(0.12),
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: const Color(0xFFFF9F43).withOpacity(0.35)),
          ),
          child: Row(children: [
            const SizedBox(
              width: 16, height: 16,
              child: CircularProgressIndicator(strokeWidth: 2, color: Color(0xFFFF9F43)),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                !ollamaOk
                    ? 'El modelo de IA todavía no está disponible'
                          '${ollamaError != null ? " ($ollamaError)" : ""}. Reintentando…'
                    : 'El modelo "${ollamaModelName ?? ""}" todavía se está descargando. '
                          'Esto puede tardar varios minutos la primera vez.',
                style: const TextStyle(color: Color(0xFFFF9F43), fontSize: 12.5, height: 1.3),
              ),
            ),
          ]),
        ),
      ],
      Container(
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(
          color: accent.withOpacity(0.07),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: accent.withOpacity(0.3)),
        ),
        child: Row(children: [
          Container(
            width: 42, height: 42,
            decoration: BoxDecoration(
              color: accent.withOpacity(0.15),
              borderRadius: BorderRadius.circular(10),
            ),
            child: const Center(child: Text('📄', style: TextStyle(fontSize: 20))),
          ),
          const SizedBox(width: 12),
          Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(bookFilename ?? '', style: const TextStyle(
                color: Colors.white, fontSize: 13, fontWeight: FontWeight.w600),
                overflow: TextOverflow.ellipsis),
            Text('$mb MB · listo para analizar',
                style: const TextStyle(color: Colors.white38, fontSize: 11)),
          ])),
          TextButton(
            onPressed: onUpload,
            child: Text('cambiar', style: TextStyle(color: accent, fontSize: 12)),
          ),
        ]),
      ),
      const SizedBox(height: 12),
      SizedBox(
        width: double.infinity,
        child: ElevatedButton.icon(
          icon: Icon(modelBlocked ? Icons.hourglass_top_rounded : Icons.auto_awesome, size: 18),
          label: Text(
            modelBlocked
                ? 'Esperando al modelo de IA…'
                : (hasBrief ? '✨ Generar ideas con brief' : 'Generar ideas de merch'),
          ),
          style: ElevatedButton.styleFrom(
            backgroundColor: modelBlocked
                ? Colors.white12
                : (hasBrief ? const Color(0xFF00D2FF) : accent),
            foregroundColor: modelBlocked ? Colors.white38 : Colors.black,
            padding: const EdgeInsets.symmetric(vertical: 14),
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
            textStyle: GoogleFonts.spaceGrotesk(fontSize: 15, fontWeight: FontWeight.w700),
          ),
          // v59.2: bloqueado mientras el modelo no esté confirmado disponible
          onPressed: modelBlocked ? null : onAnalyze,
        ),
      ),
    ]);
  }
}

// ─── Drop zone ────────────────────────────────────────────────────────────────

class _DropZone extends StatelessWidget {
  final VoidCallback onUpload;
  const _DropZone({required this.onUpload});

  @override
  Widget build(BuildContext context) {
    final accent = Theme.of(context).colorScheme.primary;
    return GestureDetector(
      onTap: onUpload,
      child: Container(
        width: double.infinity,
        padding: const EdgeInsets.symmetric(vertical: 36),
        decoration: BoxDecoration(
          color: accent.withOpacity(0.04),
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: accent.withOpacity(0.25), width: 1.5,
              style: BorderStyle.solid),
        ),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Container(
            width: 64, height: 64,
            decoration: BoxDecoration(
              color: accent.withOpacity(0.12),
              shape: BoxShape.circle,
            ),
            child: Icon(Icons.upload_file_rounded, size: 32, color: accent),
          ),
          const SizedBox(height: 14),
          Text('Subir libro o PDF',
              style: GoogleFonts.spaceGrotesk(
                  fontSize: 16, fontWeight: FontWeight.w700, color: Colors.white)),
          const SizedBox(height: 4),
          const Text('Toca para seleccionar archivo · PDF o TXT · máx 50 MB',
              style: TextStyle(color: Colors.white38, fontSize: 12)),
        ]),
      ),
    );
  }
}

// ─── FIX 1: Progreso de subida con barra real ────────────────────────────────

class _UploadingProgress extends StatelessWidget {
  final String? filename;
  final double pct;
  const _UploadingProgress({this.filename, required this.pct});

  @override
  Widget build(BuildContext context) {
    final accent   = Theme.of(context).colorScheme.primary;
    final pctText  = '${(pct * 100).toInt()}%';
    final barColor = pct < 0.5
        ? const Color(0xFF7C5CFC)
        : pct < 0.9
            ? const Color(0xFF00D2FF)
            : const Color(0xFF00FF87);

    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        color: accent.withOpacity(0.07),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: accent.withOpacity(0.3)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          const SizedBox(
            width: 16, height: 16,
            child: CircularProgressIndicator(strokeWidth: 2,
                valueColor: AlwaysStoppedAnimation(Color(0xFFE8FF47))),
          ),
          const SizedBox(width: 10),
          Expanded(child: Text(
            filename != null ? 'Subiendo $filename…' : 'Subiendo archivo…',
            style: GoogleFonts.spaceGrotesk(
                color: Colors.white, fontWeight: FontWeight.w600, fontSize: 13),
            overflow: TextOverflow.ellipsis,
          )),
          Text(pctText, style: GoogleFonts.spaceGrotesk(
              color: barColor, fontWeight: FontWeight.w800, fontSize: 16)),
        ]),
        const SizedBox(height: 14),
        // Barra de progreso principal
        Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
            Text('Progreso de subida',
                style: const TextStyle(color: Colors.white54, fontSize: 11)),
            Text(pctText,
                style: TextStyle(color: barColor, fontSize: 11, fontWeight: FontWeight.w700)),
          ]),
          const SizedBox(height: 6),
          ClipRRect(
            borderRadius: BorderRadius.circular(8),
            child: AnimatedContainer(
              duration: const Duration(milliseconds: 300),
              height: 8,
              child: LinearProgressIndicator(
                value: pct.clamp(0.0, 1.0),
                backgroundColor: Colors.white10,
                valueColor: AlwaysStoppedAnimation<Color>(barColor),
                minHeight: 8,
              ),
            ),
          ),
        ]),
        const SizedBox(height: 10),
        Text('Verificando y procesando el archivo…',
            style: const TextStyle(color: Colors.white38, fontSize: 11)),
      ]),
    );
  }
}

// ─── Progreso de análisis ─────────────────────────────────────────────────────

// ── _AnalyzingProgress v25 — pasos detallados con status real ─────────────────
//
// Cada paso tiene:
//   • emoji + nombre descriptivo
//   • descripción de qué hace el backend en ese momento
//   • rango de porcentaje (inicio, fin)
//   • statusKey: valor exacto que devuelve la API en `status`
//
// El paso activo se resalta con borde, fondo tenue e ícono de spinner.
// Los completados muestran check verde.
// Los pendientes se muestran atenuados.

class _AnalyzingProgress extends StatelessWidget {
  final String step;       // mensaje de terminal (del backend)
  final double percent;    // 0.0 – 1.0
  final bool setupWaiting, hasBrief;
  const _AnalyzingProgress(
      {required this.step, required this.percent,
       required this.setupWaiting, required this.hasBrief});

  // ── Definición de pasos ───────────────────────────────────────────────────
  // (statusKey, emoji, título, descripción detallada, pctStart, pctEnd)
  static const _steps = [
    (
      'queued',
      '🕐',
      'En cola',
      'Esperando que la GPU esté disponible',
      0, 7,
    ),
    (
      'extracting',
      '📄',
      'Extrayendo páginas',
      'Leyendo y procesando el texto del PDF',
      8, 28,
    ),
    (
      'analyzing',
      '🧠',
      'Ollama analizando',
      'El modelo de IA lee el libro y extrae temas, personajes y mood',
      29, 61,
    ),
    (
      'generating_ideas',
      '💡',
      'Generando ideas',
      'Creando 15 conceptos de merchandising únicos para este libro',
      62, 95,
    ),
    (
      'done',
      '✅',
      'Listo',
      'Ideas generadas correctamente',
      96, 100,
    ),
  ];

  @override
  Widget build(BuildContext context) {
    const accent = Color(0xFF00D2FF);
    const yellow = Color(0xFFFFBF00);
    const green  = Color(0xFF00FF87);

    final color  = setupWaiting ? yellow : accent;
    final pctInt = (percent * 100).round().clamp(0, 100);

    // Encontrar el índice del paso activo basado en porcentaje
    int activeIdx = 0;
    for (int i = _steps.length - 1; i >= 0; i--) {
      if (pctInt >= _steps[i].$5) { activeIdx = i; break; }
    }

    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        color: color.withOpacity(0.06),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: color.withOpacity(0.3)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [

        // ── Encabezado: título + porcentaje grande ──────────────────────
        Row(children: [
          SizedBox(width: 18, height: 18,
              child: CircularProgressIndicator(strokeWidth: 2,
                  valueColor: AlwaysStoppedAnimation<Color>(color))),
          const SizedBox(width: 12),
          Expanded(child: Text(
            setupWaiting
                ? '⏳ Descargando modelos IA…'
                : hasBrief
                    ? 'Generando ideas con tu brief…'
                    : 'Analizando libro…',
            style: GoogleFonts.spaceGrotesk(
                color: color, fontWeight: FontWeight.w700, fontSize: 14),
          )),
          Text(
            '$pctInt%',
            style: GoogleFonts.spaceGrotesk(
                color: color, fontWeight: FontWeight.w800, fontSize: 26,
                letterSpacing: -0.5),
          ),
        ]),

        const SizedBox(height: 14),

        // ── Barra de progreso lineal ────────────────────────────────────
        ClipRRect(
          borderRadius: BorderRadius.circular(5),
          child: Stack(children: [
            Container(height: 8, color: Colors.white.withOpacity(0.08)),
            AnimatedFractionallySizedBox(
              duration: const Duration(milliseconds: 600),
              curve: Curves.easeOutCubic,
              widthFactor: percent.clamp(0.0, 1.0),
              heightFactor: 1.0,
              child: Container(
                decoration: BoxDecoration(
                  gradient: LinearGradient(colors: [color.withOpacity(0.6), color]),
                  boxShadow: [BoxShadow(color: color.withOpacity(0.5), blurRadius: 8)],
                ),
              ),
            ),
          ]),
        ),

        const SizedBox(height: 16),

        // ── Lista de pasos ──────────────────────────────────────────────
        if (!setupWaiting)
          ...List.generate(_steps.length, (i) {
            final s       = _steps[i];
            final isDone  = pctInt >= s.$6;        // paso completado
            final isActive = i == activeIdx && pctInt < 100;
            final isPending = !isDone && !isActive;

            final stepColor = isDone
                ? green
                : isActive
                    ? color
                    : Colors.white24;

            return AnimatedContainer(
              duration: const Duration(milliseconds: 300),
              margin: const EdgeInsets.only(bottom: 8),
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              decoration: BoxDecoration(
                color: isActive
                    ? color.withOpacity(0.09)
                    : isDone
                        ? green.withOpacity(0.05)
                        : Colors.transparent,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(
                  color: isActive
                      ? color.withOpacity(0.35)
                      : isDone
                          ? green.withOpacity(0.2)
                          : Colors.white.withOpacity(0.06),
                ),
              ),
              child: Row(children: [
                // ícono de estado
                SizedBox(
                  width: 22, height: 22,
                  child: isActive
                      ? CircularProgressIndicator(
                          strokeWidth: 2,
                          valueColor: AlwaysStoppedAnimation<Color>(color))
                      : Center(child: Text(
                          isDone ? '✓' : s.$2,
                          style: TextStyle(
                              fontSize: isDone ? 13 : 14,
                              color: stepColor,
                              fontWeight: FontWeight.w700),
                        )),
                ),
                const SizedBox(width: 12),
                Expanded(child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      s.$3,
                      style: GoogleFonts.spaceGrotesk(
                        color: isPending ? Colors.white30 : Colors.white,
                        fontWeight: isActive ? FontWeight.w700 : FontWeight.w500,
                        fontSize: 13,
                      ),
                    ),
                    if (isActive || isDone) ...[
                      const SizedBox(height: 2),
                      Text(
                        s.$4,
                        style: TextStyle(
                            color: isPending
                                ? Colors.white12
                                : isDone
                                    ? green.withOpacity(0.7)
                                    : color.withOpacity(0.7),
                            fontSize: 11),
                      ),
                    ],
                  ],
                )),
                // badge de porcentaje del paso activo
                if (isActive)
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                    decoration: BoxDecoration(
                      color: color.withOpacity(0.15),
                      borderRadius: BorderRadius.circular(6),
                    ),
                    child: Text(
                      '$pctInt%',
                      style: TextStyle(
                          color: color, fontSize: 11, fontWeight: FontWeight.w700),
                    ),
                  ),
                if (isDone)
                  Icon(Icons.check_circle_rounded, color: green, size: 16),
              ]),
            );
          }),

        // ── Mensaje de setup / terminal ─────────────────────────────────
        if (setupWaiting) ...[
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: yellow.withOpacity(0.08),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: yellow.withOpacity(0.25)),
            ),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              const Icon(Icons.download_rounded, size: 16, color: Color(0xFFFFBF00)),
              const SizedBox(width: 10),
              Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                const Text('Primera ejecución',
                    style: TextStyle(color: Color(0xFFFFBF00),
                        fontWeight: FontWeight.w700, fontSize: 12)),
                const SizedBox(height: 3),
                const Text('Descargando los modelos de IA (10–15 min). Solo ocurre una vez.',
                    style: TextStyle(color: Colors.white54, fontSize: 11)),
              ])),
            ]),
          ),
        ] else if (step.isNotEmpty) ...[
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            decoration: BoxDecoration(
              color: Colors.white.withOpacity(0.03),
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: Colors.white.withOpacity(0.06)),
            ),
            child: Row(children: [
              const Icon(Icons.terminal_rounded, size: 13, color: Colors.white24),
              const SizedBox(width: 8),
              Expanded(child: Text(
                step,
                style: const TextStyle(
                    color: Colors.white38, fontSize: 11, fontFamily: 'monospace'),
              )),
            ]),
          ),
        ],
      ]),
    );
  }
}

// ── Ideas header con modo cola — FIX 4 + FIX 7 ───────────────────────────────

class _IdeasHeaderWithQueue extends StatelessWidget {
  final int count, currentPage, pageSize;
  final bool hasBrief, queueMode;
  final Set<String> queueSelected;
  final ValueChanged<int> onPageChanged;
  final VoidCallback onToggleQueue;
  final VoidCallback onGenerateQueue;

  const _IdeasHeaderWithQueue({
    required this.count, required this.hasBrief,
    required this.currentPage, required this.pageSize,
    required this.queueMode, required this.queueSelected,
    required this.onPageChanged,
    required this.onToggleQueue,
    required this.onGenerateQueue,
  });

  @override
  Widget build(BuildContext context) {
    final totalPages = (count / pageSize).ceil().clamp(1, 9999);
    final start      = currentPage * pageSize + 1;
    final end        = ((currentPage + 1) * pageSize).clamp(0, count);

    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(children: [
        _SectionLabel('IDEAS GENERADAS ($count)'),
        const Spacer(),
        // FIX 7: Botón modo cola
        GestureDetector(
          onTap: onToggleQueue,
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 200),
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
            decoration: BoxDecoration(
              color: queueMode
                  ? const Color(0xFFE8FF47).withOpacity(0.15)
                  : Colors.white.withOpacity(0.07),
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: queueMode
                  ? const Color(0xFFE8FF47).withOpacity(0.5)
                  : Colors.white12),
            ),
            child: Row(mainAxisSize: MainAxisSize.min, children: [
              Icon(queueMode ? Icons.checklist_rounded : Icons.queue_rounded,
                  size: 13,
                  color: queueMode ? const Color(0xFFE8FF47) : Colors.white54),
              const SizedBox(width: 4),
              Text(
                queueMode
                    ? (queueSelected.isEmpty ? 'Seleccionando…' : '${queueSelected.length} en cola')
                    : 'Generar varias',
                style: TextStyle(
                  fontSize: 11, fontWeight: FontWeight.w600,
                  color: queueMode ? const Color(0xFFE8FF47) : Colors.white54,
                ),
              ),
            ]),
          ),
        ),
        if (hasBrief) ...[
          const SizedBox(width: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
            decoration: BoxDecoration(
              color: const Color(0xFF00D2FF).withOpacity(0.15),
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: const Color(0xFF00D2FF).withOpacity(0.4)),
            ),
            child: Text('+ brief aplicado',
                style: GoogleFonts.spaceGrotesk(
                    fontSize: 10, color: const Color(0xFF00D2FF), fontWeight: FontWeight.w600)),
          ),
        ],
      ]),

      // Botón de generar cola — FIX 7
      if (queueMode && queueSelected.isNotEmpty) ...[
        const SizedBox(height: 10),
        SizedBox(
          width: double.infinity,
          child: ElevatedButton.icon(
            icon: const Icon(Icons.auto_awesome, size: 16),
            label: Text('Generar ${queueSelected.length} diseño${queueSelected.length > 1 ? 's' : ''} en cola'),
            style: ElevatedButton.styleFrom(
              backgroundColor: const Color(0xFFE8FF47),
              foregroundColor: Colors.black,
              padding: const EdgeInsets.symmetric(vertical: 12),
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
              textStyle: GoogleFonts.spaceGrotesk(fontWeight: FontWeight.w700, fontSize: 13),
            ),
            onPressed: onGenerateQueue,
          ),
        ),
      ],

      // Paginación
      if (totalPages > 1) ...[
        const SizedBox(height: 10),
        Row(children: [
          Text('Mostrando $start–$end de $count ideas',
              style: const TextStyle(color: Colors.white38, fontSize: 11)),
          const Spacer(),
          Row(mainAxisSize: MainAxisSize.min, children: [
            _PageBtn(
              icon: Icons.chevron_left_rounded,
              enabled: currentPage > 0,
              onTap: () => onPageChanged(currentPage - 1),
            ),
            const SizedBox(width: 4),
            ...List.generate(totalPages, (i) {
              final isCurrent = i == currentPage;
              return GestureDetector(
                onTap: () => onPageChanged(i),
                child: Container(
                  margin: const EdgeInsets.symmetric(horizontal: 2),
                  width: 26, height: 26,
                  decoration: BoxDecoration(
                    color: isCurrent
                        ? const Color(0xFFE8FF47)
                        : Colors.white.withOpacity(0.07),
                    borderRadius: BorderRadius.circular(6),
                    border: Border.all(
                      color: isCurrent
                          ? const Color(0xFFE8FF47)
                          : Colors.white12,
                    ),
                  ),
                  child: Center(
                    child: Text('${i + 1}',
                        style: TextStyle(
                          color: isCurrent ? Colors.black : Colors.white54,
                          fontSize: 11,
                          fontWeight: isCurrent ? FontWeight.w800 : FontWeight.w400,
                        )),
                  ),
                ),
              );
            }),
            const SizedBox(width: 4),
            _PageBtn(
              icon: Icons.chevron_right_rounded,
              enabled: currentPage < totalPages - 1,
              onTap: () => onPageChanged(currentPage + 1),
            ),
          ]),
        ]),
      ],
    ]);
  }
}

class _PageBtn extends StatelessWidget {
  final IconData icon;
  final bool enabled;
  final VoidCallback onTap;
  const _PageBtn({required this.icon, required this.enabled, required this.onTap});
  @override
  Widget build(BuildContext context) => GestureDetector(
    onTap: enabled ? onTap : null,
    child: Container(
      width: 28, height: 28,
      decoration: BoxDecoration(
        color: Colors.white.withOpacity(enabled ? 0.07 : 0.03),
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: enabled ? Colors.white.withOpacity(0.12) : Colors.white10),
      ),
      child: Icon(icon, size: 16,
          color: enabled ? Colors.white60 : Colors.white.withOpacity(0.12)),
    ),
  );
}

// ── Idea Card — FIX 3: botón generar siempre activo cuando hay bookId ─────────

class _IdeaCard extends StatefulWidget {
  final Map<String, dynamic> idea;
  final int index;
  final String bookId, garment, style;
  final String? trendKey, learnedStyleId;
  final bool isSelected, isQueued, queueMode;
  final VoidCallback onSelect, onQueueToggle;

  const _IdeaCard({
    required this.idea, required this.index,
    required this.bookId,
    required this.garment, required this.style,
    this.trendKey, this.learnedStyleId,
    required this.isSelected, required this.isQueued,
    required this.queueMode,
    required this.onSelect, required this.onQueueToggle,
  });

  @override
  State<_IdeaCard> createState() => _IdeaCardState();
}

class _IdeaCardState extends State<_IdeaCard>
    with SingleTickerProviderStateMixin {
  late AnimationController _expand;
  bool _expanded = false;

  @override
  void initState() {
    super.initState();
    _expand = AnimationController(
        vsync: this, duration: const Duration(milliseconds: 250));
  }

  @override
  void dispose() { _expand.dispose(); super.dispose(); }

  void _toggle() {
    setState(() => _expanded = !_expanded);
    _expanded ? _expand.forward() : _expand.reverse();
  }

  @override
  Widget build(BuildContext context) {
    final idea   = widget.idea;
    final paleta = (idea['paleta'] as List?)?.cast<String>() ?? [];
    final sel    = widget.isSelected;
    final queued = widget.isQueued;
    final accent = sel    ? const Color(0xFFE8FF47)
                 : queued ? const Color(0xFF00FF87)
                 :           const Color(0xFF7C5CFC);

    // FIX 3: Verificar que bookId existe antes de habilitar el botón
    final canGenerate = widget.bookId.isNotEmpty;

    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      decoration: BoxDecoration(
        color: const Color(0xFF1A1A1A),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: queued
            ? const Color(0xFF00FF87).withOpacity(0.5)
            : sel
                ? const Color(0xFFE8FF47).withOpacity(0.5)
                : Colors.white10),
      ),
      child: Column(children: [
        InkWell(
          onTap: _toggle,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(16)),
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Row(children: [
              Container(
                width: 28, height: 28,
                decoration: BoxDecoration(
                  color: accent.withOpacity(0.15),
                  shape: BoxShape.circle,
                ),
                child: Center(child: Text('${widget.index + 1}',
                    style: TextStyle(color: accent, fontSize: 12,
                        fontWeight: FontWeight.w800))),
              ),
              const SizedBox(width: 12),
              Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(idea['nombre'] ?? '',
                    style: GoogleFonts.spaceGrotesk(
                        fontWeight: FontWeight.w700, fontSize: 14, color: Colors.white)),
                const SizedBox(height: 2),
                Text(idea['descripcion'] ?? '',
                    style: const TextStyle(color: Colors.white54, fontSize: 12),
                    maxLines: _expanded ? 10 : 2,
                    overflow: _expanded ? TextOverflow.visible : TextOverflow.ellipsis),
                // Fuente narrativa: visible siempre — da contexto concreto al card
                if ((idea['fuente_narrativa'] as String?)?.isNotEmpty == true) ...[ 
                  const SizedBox(height: 4),
                  Row(children: [
                    const Icon(Icons.link_rounded, size: 10, color: Color(0xFF7C5CFC)),
                    const SizedBox(width: 4),
                    Expanded(
                      child: Text(idea['fuente_narrativa'] ?? '',
                          style: const TextStyle(
                              color: Color(0xFF7C5CFC), fontSize: 10,
                              fontStyle: FontStyle.italic),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis),
                    ),
                  ]),
                ],
              ])),
              const SizedBox(width: 8),
              Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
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
                const SizedBox(height: 6),
                Icon(_expanded ? Icons.keyboard_arrow_up_rounded : Icons.keyboard_arrow_down_rounded,
                    color: Colors.white24, size: 18),
              ]),
            ]),
          ),
        ),

        if (paleta.isNotEmpty)
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
            child: Row(children: [
              const Text('Paleta: ', style: TextStyle(color: Colors.white38, fontSize: 11)),
              ...paleta.take(5).map((hex) {
                Color c;
                try { c = Color(int.parse('FF${hex.replaceAll('#', '')}', radix: 16)); }
                catch (_) { c = Colors.grey; }
                return Tooltip(
                  message: hex,
                  child: Container(
                    width: 20, height: 20,
                    margin: const EdgeInsets.only(right: 5),
                    decoration: BoxDecoration(
                      color: c, shape: BoxShape.circle,
                      border: Border.all(color: Colors.white12),
                    ),
                  ),
                );
              }),
            ]),
          ),

        AnimatedSize(
          duration: const Duration(milliseconds: 250),
          curve: Curves.easeInOut,
          child: _expanded ? _IdeaDetail(idea: idea) : const SizedBox.shrink(),
        ),

        Padding(
          padding: const EdgeInsets.fromLTRB(14, 4, 14, 14),
          child: Row(children: [
            // FIX 7: En modo cola mostrar checkbox; si no, botón favorito
            if (widget.queueMode)
              Expanded(
                child: OutlinedButton.icon(
                  icon: Icon(queued ? Icons.check_box_rounded : Icons.check_box_outline_blank_rounded,
                      size: 16, color: queued ? const Color(0xFF00FF87) : Colors.white38),
                  label: Text(queued ? 'En cola' : 'Agregar a cola',
                      style: TextStyle(
                          color: queued ? const Color(0xFF00FF87) : Colors.white54,
                          fontSize: 12)),
                  style: OutlinedButton.styleFrom(
                    side: BorderSide(
                        color: queued ? const Color(0xFF00FF87).withOpacity(0.5) : Colors.white12),
                    padding: const EdgeInsets.symmetric(vertical: 10),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                  ),
                  onPressed: widget.onQueueToggle,
                ),
              )
            else
              Expanded(
                child: OutlinedButton.icon(
                  icon: Icon(sel ? Icons.favorite_rounded : Icons.favorite_border_rounded,
                      size: 16, color: sel ? const Color(0xFFE8FF47) : Colors.white38),
                  label: Text(sel ? 'Seleccionada' : 'Seleccionar',
                      style: TextStyle(
                          color: sel ? const Color(0xFFE8FF47) : Colors.white54,
                          fontSize: 12)),
                  style: OutlinedButton.styleFrom(
                    side: BorderSide(
                        color: sel ? const Color(0xFFE8FF47).withOpacity(0.5) : Colors.white12),
                    padding: const EdgeInsets.symmetric(vertical: 10),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                  ),
                  onPressed: widget.onSelect,
                ),
              ),
            const SizedBox(width: 10),
            // FIX 3: Botón Generar diseño — siempre habilitado si hay bookId
            Expanded(
              flex: 2,
              child: ElevatedButton.icon(
                icon: const Icon(Icons.auto_awesome, size: 16),
                label: const Text('Generar diseño', style: TextStyle(fontSize: 13)),
                style: ElevatedButton.styleFrom(
                  backgroundColor: canGenerate
                      ? const Color(0xFF7C5CFC)
                      : Colors.white12,
                  foregroundColor: canGenerate ? Colors.white : Colors.white38,
                  padding: const EdgeInsets.symmetric(vertical: 10),
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                ),
                // FIX 3: Siempre llama a Navigator con los datos correctos
                onPressed: canGenerate ? () {
                  widget.onSelect();
                  Navigator.pushNamed(context, '/generate', arguments: {
                    'idea':             idea,
                    'book_id':          widget.bookId,
                    'idea_index':       widget.index,
                    'garment':          widget.garment,
                    'style':            widget.style,
                    'learned_style_id': widget.learnedStyleId ?? '',  // FIX 26b
                    'trend_key':        widget.trendKey ?? '',          // FIX: pasar tendencia
                  });
                } : null,
              ),
            ),
          ]),
        ),
      ]),
    );
  }
}

// ── Detalle expandible de la idea ─────────────────────────────────────────────

class _IdeaDetail extends StatelessWidget {
  final Map<String, dynamic> idea;
  const _IdeaDetail({required this.idea});

  @override
  Widget build(BuildContext context) {
    final central     = idea['elemento_central'] as String?;
    final composicion = idea['composicion'] as String?;
    final fuente      = idea['fuente_narrativa'] as String?;
    final prompt  = idea['prompt_en'] as String?;
    final neg     = idea['negative_prompt'] as String?;

    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        const Divider(color: Colors.white10, height: 20),
        if (central != null) ...[
          _DetailRow(icon: Icons.crop_free_rounded, label: 'Elemento central', value: central),
          const SizedBox(height: 8),
        ],
        if (composicion != null) ...[
          _DetailRow(icon: Icons.grid_view_rounded, label: 'Composición', value: composicion),
          const SizedBox(height: 8),
        ],
        if (fuente != null) ...[
          _DetailRow(icon: Icons.menu_book_rounded, label: 'Fuente narrativa', value: fuente),
          const SizedBox(height: 8),
        ],
        if (prompt != null) ...[
          _DetailRow(icon: Icons.code_rounded, label: 'Prompt (EN)', value: prompt, mono: true),
          const SizedBox(height: 8),
        ],
        if (neg != null)
          _DetailRow(icon: Icons.block_rounded, label: 'Negative prompt', value: neg, mono: true),
      ]),
    );
  }
}

class _DetailRow extends StatelessWidget {
  final IconData icon;
  final String label, value;
  final bool mono;
  const _DetailRow({required this.icon, required this.label, required this.value, this.mono = false});

  @override
  Widget build(BuildContext context) {
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(children: [
        Icon(icon, size: 12, color: Colors.white24),
        const SizedBox(width: 5),
        Text(label, style: const TextStyle(color: Colors.white24, fontSize: 10,
            fontWeight: FontWeight.w600, letterSpacing: 0.5)),
      ]),
      const SizedBox(height: 4),
      Container(
        width: double.infinity,
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(
          color: Colors.white.withOpacity(0.04),
          borderRadius: BorderRadius.circular(8),
        ),
        child: Text(value,
            style: TextStyle(
                color: Colors.white70, fontSize: 11,
                fontFamily: mono ? 'monospace' : null)),
      ),
    ]);
  }
}

// ── Botón generar más ideas ───────────────────────────────────────────────────

class _MoreIdeasButton extends StatelessWidget {
  final bool generating;
  final int totalIdeas;
  final VoidCallback? onGenerate;
  const _MoreIdeasButton({
    required this.generating, required this.totalIdeas, this.onGenerate});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: const Color(0xFF141414),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(
          color: generating
              ? const Color(0xFF7C5CFC).withOpacity(0.4)
              : Colors.white10,
        ),
      ),
      child: generating
          ? Row(mainAxisAlignment: MainAxisAlignment.center, children: [
              const SizedBox(
                width: 16, height: 16,
                child: CircularProgressIndicator(
                  strokeWidth: 2,
                  valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)),
                ),
              ),
              const SizedBox(width: 12),
              Text('Generando 15 ideas adicionales…',
                  style: GoogleFonts.spaceGrotesk(
                      color: const Color(0xFF7C5CFC),
                      fontWeight: FontWeight.w600,
                      fontSize: 13)),
            ])
          : Column(children: [
              Text('Tienes $totalIdeas ideas en total',
                  style: const TextStyle(color: Colors.white38, fontSize: 11)),
              const SizedBox(height: 8),
              SizedBox(
                width: double.infinity,
                child: OutlinedButton.icon(
                  icon: const Text('✨', style: TextStyle(fontSize: 14)),
                  label: Text(
                    'Generar 15 ideas más',
                    style: GoogleFonts.spaceGrotesk(
                        fontWeight: FontWeight.w600, fontSize: 13),
                  ),
                  style: OutlinedButton.styleFrom(
                    foregroundColor: const Color(0xFF7C5CFC),
                    side: BorderSide(
                      color: onGenerate != null
                          ? const Color(0xFF7C5CFC).withOpacity(0.5)
                          : Colors.white10,
                    ),
                    padding: const EdgeInsets.symmetric(vertical: 12),
                    shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(10)),
                  ),
                  onPressed: onGenerate,
                ),
              ),
            ]),
    );
  }
}

// ── Shared widgets ────────────────────────────────────────────────────────────

class _ActiveBadge extends StatelessWidget {
  final String icon, label;
  final Color color;
  final VoidCallback onClose;
  const _ActiveBadge({required this.icon, required this.label,
      required this.color, required this.onClose});

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.all(12),
    margin: const EdgeInsets.only(bottom: 12),
    decoration: BoxDecoration(
      color: color.withOpacity(0.1),
      borderRadius: BorderRadius.circular(12),
      border: Border.all(color: color.withOpacity(0.4)),
    ),
    child: Row(children: [
      Text(icon, style: const TextStyle(fontSize: 18)),
      const SizedBox(width: 10),
      Expanded(child: Text(label,
          style: const TextStyle(color: Colors.white70, fontSize: 13))),
      GestureDetector(onTap: onClose,
          child: const Icon(Icons.close, size: 16, color: Colors.white38)),
    ]),
  );
}

class _SectionLabel extends StatelessWidget {
  final String text;
  const _SectionLabel(this.text);
  @override
  Widget build(BuildContext context) => Text(text,
      style: GoogleFonts.spaceGrotesk(
          fontSize: 11, color: Colors.white38, letterSpacing: 2,
          fontWeight: FontWeight.w700));
}

class _ChipSelector extends StatelessWidget {
  final List<String> items;
  final String selected;
  final ValueChanged<String> onSelect;
  final Color accent;
  const _ChipSelector({required this.items, required this.selected,
      required this.onSelect, required this.accent});

  @override
  Widget build(BuildContext context) => Wrap(
    spacing: 8, runSpacing: 8,
    children: items.map((item) {
      final isSel = item == selected;
      return GestureDetector(
        onTap: () => onSelect(item),
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 150),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
          decoration: BoxDecoration(
            color: isSel ? accent : accent.withOpacity(0.08),
            borderRadius: BorderRadius.circular(20),
            border: Border.all(color: accent.withOpacity(isSel ? 1 : 0.25)),
          ),
          child: Text(item, style: GoogleFonts.spaceGrotesk(
            color: isSel ? Colors.black : Colors.white60,
            fontWeight: FontWeight.w600, fontSize: 13,
          )),
        ),
      );
    }).toList(),
  );
}

class _ClientBriefSection extends StatelessWidget {
  final TextEditingController controller;
  final bool expanded;
  final List<String> suggestions;
  final VoidCallback onToggle;
  final ValueChanged<String> onSuggestion;

  const _ClientBriefSection({
    required this.controller, required this.expanded,
    required this.suggestions, required this.onToggle, required this.onSuggestion,
  });

  @override
  Widget build(BuildContext context) {
    final hasText = controller.text.trim().isNotEmpty;
    const accent  = Color(0xFF00D2FF);

    return AnimatedContainer(
      duration: const Duration(milliseconds: 250),
      decoration: BoxDecoration(
        color: hasText ? accent.withOpacity(0.07) : Colors.white.withOpacity(0.04),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: hasText ? accent.withOpacity(0.35) : Colors.white12),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        GestureDetector(
          onTap: onToggle,
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Row(children: [
              Container(
                width: 34, height: 34,
                decoration: BoxDecoration(
                  color: accent.withOpacity(0.15),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: const Center(child: Text('💬', style: TextStyle(fontSize: 16))),
              ),
              const SizedBox(width: 12),
              Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('Brief del cliente', style: GoogleFonts.spaceGrotesk(
                    fontWeight: FontWeight.w700, fontSize: 14, color: Colors.white)),
                Text(
                  hasText
                      ? (controller.text.length > 45
                          ? '${controller.text.substring(0, 45)}…'
                          : controller.text)
                      : 'Indicaciones para personalizar las ideas',
                  style: TextStyle(color: hasText ? accent : Colors.white38, fontSize: 12),
                ),
              ])),
              Icon(expanded
                  ? Icons.keyboard_arrow_up_rounded
                  : Icons.keyboard_arrow_down_rounded,
                  color: Colors.white38, size: 20),
            ]),
          ),
        ),
        if (expanded) ...[
          const Divider(color: Colors.white10, height: 1),
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 10, 14, 6),
            child: Wrap(spacing: 6, runSpacing: 6,
              children: suggestions.map((s) => GestureDetector(
                onTap: () => onSuggestion(s),
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                  decoration: BoxDecoration(
                    color: Colors.white.withOpacity(0.06),
                    borderRadius: BorderRadius.circular(20),
                    border: Border.all(color: Colors.white12),
                  ),
                  child: Text(s, style: const TextStyle(color: Colors.white60, fontSize: 11)),
                ),
              )).toList(),
            ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 4, 14, 14),
            child: TextField(
              controller: controller,
              maxLines: 4, minLines: 3,
              style: GoogleFonts.spaceGrotesk(color: Colors.white, fontSize: 13),
              decoration: InputDecoration(
                hintText: 'Ej: "Estética oscura para fans del metal. Colores: negro, rojo, dorado."',
                hintStyle: const TextStyle(color: Colors.white24, fontSize: 12),
                filled: true,
                fillColor: Colors.white.withOpacity(0.04),
                border: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(12),
                    borderSide: const BorderSide(color: Colors.white12)),
                focusedBorder: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(12),
                    borderSide: const BorderSide(color: accent)),
                enabledBorder: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(12),
                    borderSide: const BorderSide(color: Colors.white12)),
                contentPadding: const EdgeInsets.all(12),
                suffixIcon: controller.text.isNotEmpty
                    ? IconButton(
                        icon: const Icon(Icons.clear_rounded, size: 16, color: Colors.white38),
                        onPressed: () => controller.clear())
                    : null,
              ),
            ),
          ),
        ],
      ]),
    );
  }
}

// ── GPU Monitor Badge — FIX 26a ───────────────────────────────────────────────
// Chip flotante en el AppBar que hace polling cada 5s a /api/gpu/status.
// Muestra: "🧠 Ollama: llama3.1:8b", "🎨 ComfyUI: generando", o nada si está vacío.

class _GpuMonitorBadge extends StatefulWidget {
  const _GpuMonitorBadge();

  @override
  State<_GpuMonitorBadge> createState() => _GpuMonitorBadgeState();
}

class _GpuMonitorBadgeState extends State<_GpuMonitorBadge> {
  Timer?  _timer;
  String? _label;       // null = nada activo, ocultar badge
  Color   _color = const Color(0xFF7C5CFC);
  String  _icon  = '';

  @override
  void initState() {
    super.initState();
    _poll();
    _timer = Timer.periodic(const Duration(seconds: 5), (_) => _poll());
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _poll() async {
    try {
      final api  = context.read<ApiService>();
      final data = await api.gpuStatus();
      final ol   = (data['ollama']  as Map?) ?? {};
      final cy   = (data['comfyui'] as Map?) ?? {};

      String? newLabel;
      Color   newColor = const Color(0xFF7C5CFC);
      String  newIcon  = '';

      if (ol['loaded_model'] != null) {
        // Ollama tiene un modelo en VRAM
        final modelName = ol['loaded_model'] as String;
        // Recortar nombre largo: "llama3.1:8b" → "llama3.1"
        final short = modelName.split(':').first;
        newLabel = short;
        newColor = const Color(0xFF7C5CFC);
        newIcon  = '🧠';
      } else if ((cy['queue_running'] as int? ?? 0) > 0) {
        // ComfyUI generando imagen
        newLabel = 'Flux';
        newColor = const Color(0xFF00D2FF);
        newIcon  = '🎨';
      } else if (ol['running'] == true || cy['running'] == true) {
        // Servicios activos pero VRAM libre
        newLabel = null;
      }

      if (mounted) {
        setState(() {
          _label = newLabel;
          _color = newColor;
          _icon  = newIcon;
        });
      }
    } catch (_) {
      // silencioso — no mostrar errores de red en el badge
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_label == null) return const SizedBox.shrink();

    return Padding(
      padding: const EdgeInsets.only(right: 4, top: 10, bottom: 10),
      child: Tooltip(
        message: '$_icon GPU activa: $_label',
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
          decoration: BoxDecoration(
            color: _color.withOpacity(0.18),
            borderRadius: BorderRadius.circular(20),
            border: Border.all(color: _color.withOpacity(0.5)),
          ),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            Text(_icon, style: const TextStyle(fontSize: 12)),
            const SizedBox(width: 4),
            Text(
              _label!,
              style: TextStyle(
                color: _color,
                fontSize: 11,
                fontWeight: FontWeight.w700,
                letterSpacing: 0.3,
              ),
            ),
          ]),
        ),
      ),
    );
  }
}
