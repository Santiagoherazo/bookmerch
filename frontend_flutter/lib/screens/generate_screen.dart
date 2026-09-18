// ── Generate Screen v26 ───────────────────────────────────────────────────────
// FIX 3: Botón generar ejecuta correctamente la generación
// FIX 5: Sesión persiste entre recargas
// FIX 7: Modo cola — genera múltiples imágenes en cadena
// FIX 8: Barra de progreso de 0 a 100 en generación de imágenes
// FIX 26b: learnedStyleId recibido desde args y enviado al backend
// FIX 26a: GPU Monitor badge en AppBar

import 'dart:async';
import 'package:flutter/material.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:provider/provider.dart';
import 'package:cached_network_image/cached_network_image.dart';
import '../services/api_service.dart';
import '../services/session_service.dart';

class GenerateScreen extends StatefulWidget {
  const GenerateScreen({super.key});
  @override
  State<GenerateScreen> createState() => _GenerateScreenState();
}

class _GenerateScreenState extends State<GenerateScreen>
    with SingleTickerProviderStateMixin {

  // Args (individual)
  Map<String, dynamic>? _idea;
  String? _bookId;
  int?    _ideaIndex;
  String  _garment = 'tshirt';
  String  _style   = 'lineart';
  String  _learnedStyleId = '';  // FIX 26b: estilo aprendido desde Skills
  String  _garmentColor   = '1A1A1A';  // FIX: color de prenda elegido por el usuario

  // Args (cola) — FIX 7
  bool   _isQueue  = false;
  List<Map<String, dynamic>> _queue = [];
  int    _queueDone = 0;
  List<Map<String, dynamic>> _queueResults = [];

  // Estado individual
  bool    _generating       = false;
  bool    _done             = false;
  bool    _awaitingApproval = false;  // render crudo listo, esperando que el usuario apruebe
  bool    _approving        = false;  // POST /approve en curso
  bool    _error            = false;
  String  _statusMsg     = '';
  String? _designId;
  String? _imageUrl;
  String? _imageUrlBack;                        // reverso phantom mannequin
  Timer?  _pollTimer;
  Timer?  _backPollTimer;  // FIX: timer para poll del reverso — se cancela en dispose
  int     _progress      = 0;
  String  _progressLabel = '';

  // Auto-match de estilo
  Map<String, dynamic>? _styleMatch;            // recomendación de estilo
  bool                  _matchLoading = false;
  bool                  _styleAccepted = false; // usuario aceptó la recomendación

  late AnimationController _pulse;
  bool _argsParsed = false;
  String _trendKey    = '';

  @override
  late ApiService _apiCache;   // FIX: cacheado en didChangeDependencies para usar en dispose

  @override
  void initState() {
    super.initState();
    _pulse = AnimationController(
        vsync: this, duration: const Duration(milliseconds: 1200))
      ..repeat(reverse: true);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _apiCache = context.read<ApiService>();  // FIX: cachear antes de que context se invalide
    if (_argsParsed) return;
    _argsParsed = true;

    final args =
        ModalRoute.of(context)?.settings.arguments as Map<String, dynamic>?;
    if (args != null) {
      _isQueue       = args['is_queue'] as bool? ?? false;
      _bookId        = args['book_id']  as String?;
      _garment       = (args['garment'] as String?) ?? 'tshirt';
      _style         = (args['style']   as String?) ?? 'lineart';
      _learnedStyleId = (args['learned_style_id'] as String?) ?? '';  // FIX 26b
      _garmentColor   = (args['garment_color']    as String?) ?? '1A1A1A';  // FIX: leer color de prenda
      _trendKey       = (args['trend_key']         as String?) ?? '';

      if (_isQueue) {
        // FIX 7: Modo cola
        _queue = List<Map<String, dynamic>>.from(args['queue'] ?? []);
        _queueResults = [];
        _queueDone = 0;
        WidgetsBinding.instance.addPostFrameCallback((_) => _generateNext());
      } else {
        // Individual
        _idea      = args['idea']       as Map<String, dynamic>?;
        _ideaIndex = args['idea_index'] as int?;
        // FIX 3: Auto-generar al abrir la pantalla
        WidgetsBinding.instance.addPostFrameCallback((_) async {
          // Si no hay estilo activo, buscar el mejor automáticamente
          if (_learnedStyleId.isEmpty && _idea != null) {
            await _fetchStyleMatch();
          } else {
            _generate();
          }
        });
      }
    }
  }

  @override
  void dispose() {
    _pulse.dispose();
    _pollTimer?.cancel();
    _backPollTimer?.cancel();
    // v61-FIX (auditoría, crítico #3, caso "cerrar navegador"): antes esto
    // liberaba el lock de generación del servidor solo porque el WIDGET se
    // destruía (navegar hacia atrás, cerrar la pestaña, hot-reload) —
    // aunque el job siguiera corriendo de verdad en el GPU worker. Que la
    // UI deje de mirar no significa que el job haya terminado ni que deba
    // cancelarse: el backend es quien sabe el estado real. Si se liberaba
    // acá, un segundo POST /generate podía arrancar mientras el primero
    // todavía usaba la GPU. El lock ahora solo se libera por el
    // auto-healing perezoso del backend (generate_design() en designs.py)
    // una vez que el diseño realmente esté done/error — nunca porque el
    // cliente dejó de mirar.
    super.dispose();
  }

  // ── Auto-match de estilo ───────────────────────────────────────────────

  Future<void> _fetchStyleMatch() async {
    if (_idea == null) { _generate(); return; }
    setState(() => _matchLoading = true);
    final api = context.read<ApiService>();
    try {
      final match = await api.matchStyleToIdea(_idea!);
      if (!mounted) return;
      if (match != null && (match['score'] as int? ?? 0) >= 60) {
        setState(() {
          _styleMatch   = match;
          _matchLoading = false;
        });
        // Mostrar dialog de recomendación
        await _showStyleRecommendation();
      } else {
        setState(() => _matchLoading = false);
        _generate();
      }
    } catch (_) {
      if (mounted) setState(() => _matchLoading = false);
      _generate();
    }
  }

  Future<void> _showStyleRecommendation() async {
    final match = _styleMatch;
    if (match == null || !mounted) { _generate(); return; }

    final accepted = await showDialog<String>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => _StyleRecommendationDialog(match: match),
    );

    if (!mounted) return;

    switch (accepted) {
      case 'use':
        setState(() {
          _learnedStyleId = match['style_id'] as String? ?? '';
          _styleAccepted  = true;
        });
        _generate();
      case 'skip':
        _generate();
      default:
        // 'choose' — aquí podríamos abrir un picker; por ahora skip
        _generate();
    }
  }

  // ── Generación individual ──────────────────────────────────────────────

  Future<void> _generate() async {
    if (_bookId == null || (_ideaIndex == null && !_isQueue)) {
      setState(() {
        _error     = true;
        _statusMsg = 'Faltan datos del libro o la idea. Vuelve y reintenta.';
      });
      return;
    }

    setState(() {
      _generating       = true;
      _done             = false;
      _awaitingApproval = false;
      _error            = false;
      _imageUrl         = null;
      _designId      = null;
      _statusMsg     = 'Enviando a la cola de generación…';
      _progress      = 0;
      _progressLabel = 'Iniciando…';
    });

    final api = context.read<ApiService>();
    try {
      final res = await api.generateDesign(
        bookId:         _bookId!,
        ideaIndex:      _ideaIndex!,
        garment:        _garment,
        style:          _style,
        learnedStyleId: _learnedStyleId,  // FIX 26b
        garmentColor:   _garmentColor,    // FIX: pasar color de prenda al backend
        trendKey:       _trendKey,         // FIX: pasar tendencia al backend
      );

      final designId = res['design_id'] as String?;
      if (designId == null) {
        _setError('El servidor no devolvió un design_id. Respuesta: $res');
        return;
      }
      setState(() {
        _designId  = designId;
        _statusMsg = 'En cola — esperando GPU…';
      });
      _startPolling(api, designId, onDone: null);
    } on GenerationInProgressException catch (e) {
      // FIX-SESSION: otra generación sigue activa en GPU
      _setError(
        'La GPU ya está procesando un diseño${e.activeDesignId != null ? " (ID: ${e.activeDesignId!.substring(0, 8)}…)" : ""}. '
        'Espera a que termine o usa "Limpiar sesión" si quedó colgado.',
      );
    } catch (e) {
      _setError('Error al conectar con el backend: $e');
    }
  }

  // ── FIX 7: Generación en cola ──────────────────────────────────────────

  Future<void> _generateNext() async {
    if (_queueDone >= _queue.length) {
      // Cola terminada
      setState(() {
        _generating = false;
        _done       = true;
        _statusMsg  = '✅ Cola completada — ${_queueResults.length} diseños generados';
      });
      return;
    }

    final current   = _queue[_queueDone];
    final bookId    = _bookId;
    // v61-FIX (auditoría, crítico #2): _queueDone es la posición DENTRO DE
    // LA COLA, no el índice real de la idea en el libro — usarlo mandaba
    // la idea equivocada al backend cada vez que la selección no era un
    // prefijo contiguo (ej: elegís #2, #5, #7 → se mandaban 0,1,2). Ahora
    // se usa el idea_index real que design_studio_screen.dart adjunta a
    // cada item de la cola, con _queueDone solo como último fallback por
    // si algo viejo en sesión no lo trae.
    final ideaIndex = (current['idea_index'] as int?) ?? _queueDone;

    setState(() {
      _idea             = current;
      _ideaIndex        = ideaIndex;
      _generating       = true;
      _done             = false;
      _awaitingApproval = false;
      _error            = false;
      _imageUrl         = null;
      _designId      = null;
      _progress      = 0;
      _progressLabel = 'Iniciando…';
      _statusMsg     = 'Cola ${_queueDone + 1}/${_queue.length}: ${current['nombre'] ?? ''}';
    });

    if (bookId == null) {
      _setError('Falta book_id para la generación.');
      return;
    }

    final api = context.read<ApiService>();
    try {
      final res = await api.generateDesign(
        bookId:         bookId,
        ideaIndex:      ideaIndex,
        garment:        _garment,
        style:          _style,
        learnedStyleId: _learnedStyleId,
        garmentColor:   _garmentColor,
        trendKey:       _trendKey,
      );
      final designId = res['design_id'] as String?;
      if (designId == null) {
        setState(() => _queueDone++);
        _generateNext();
        return;
      }
      setState(() { _designId = designId; });
      _startPolling(api, designId, onDone: () {
        _queueResults.add({
          'design_id': designId,
          'idea':      current,
          'image_url': _imageUrl,
        });
        setState(() { _queueDone++; });
        _generateNext();
      });
    } on GenerationInProgressException catch (e) {
      // FIX-SESSION: GPU ocupada — pausar la cola con mensaje claro
      _setError(
        'La GPU ya está procesando un diseño${e.activeDesignId != null ? " (ID: ${e.activeDesignId!.substring(0, 8)}…)" : ""}. '
        'Espera a que termine antes de continuar la cola.',
      );
    } catch (e) {
      setState(() => _queueDone++);
      _generateNext();
    }
  }

  // ── FIX 8: Polling con barra de progreso real ─────────────────────────

  void _startPolling(ApiService api, String designId, {VoidCallback? onDone}) {
    _pollTimer?.cancel();
    int ticks = 0;
    _pollTimer = Timer.periodic(const Duration(seconds: 4), (_) async {
      ticks++;
      if (!mounted) { _pollTimer?.cancel(); return; }

      // v61-FIX (auditoría, crítico #3): antes esto era 120 ticks x 4s =
      // 480s (8min), muy por debajo del deadline real del backend
      // (GENERATE_DEADLINE_SECS=1200s/20min) — y peor, al "hacer timeout"
      // el cliente BORRABA el lock de generación del servidor con
      // clearGenerationSession(), aunque el job pudiera seguir corriendo
      // ahí atrás. Eso permitía que un segundo POST /generate arrancara
      // mientras el primero todavía usaba la GPU — dos jobs pisándose.
      // CLIENT TIMEOUT no es lo mismo que JOB FAILED: ahora el umbral es
      // más largo que el del backend (21min vs 20min, con margen para que
      // el backend resuelva primero) y NO se toca el lock del servidor —
      // el propio backend hace auto-healing del lock perezoso la próxima
      // vez que alguien intenta generar (ver generate_design() en
      // designs.py), una vez que el diseño realmente esté done/error.
      if (ticks > 315) {
        _pollTimer?.cancel();
        _setError(
          'La generación está tardando más de lo esperado (>21min). '
          'Puede seguir corriendo en el servidor — revisá la Galería en unos '
          'minutos antes de reintentar.',
        );
        return;
      }

      try {
        final status   = await api.getDesignStatus(designId);
        final s        = status['status'] as String? ?? '';
        final apiPct   = (status['progress'] as num?)?.toInt() ?? 0;

        String msg;
        String label;
        int    pct;

        switch (s) {
          case 'queued':
            msg   = 'En cola — esperando GPU…';
            label = 'En cola';
            pct   = apiPct > 0 ? apiPct : (ticks < 3 ? 2 : 5);
            break;
          case 'refining_prompt':
            msg   = '🧠 Refinando prompt con IA creativa…';
            label = 'Refinando prompt';
            pct   = apiPct > 0 ? apiPct : 20;
            break;
          case 'generating':
            msg   = '🎨 Generando imagen con Flux…';
            label = 'Generando imagen';
            pct   = apiPct > 0 ? apiPct : (40 + (ticks * 2).clamp(0, 48));
            break;
          case 'awaiting_approval':
            _pollTimer?.cancel();
            if (mounted) {
              final imgUrl = api.designImageUrl(designId);
              setState(() {
                _generating       = false;
                _awaitingApproval = true;
                _imageUrl         = imgUrl;
                _statusMsg        = 'Revisá el diseño y aprobalo para continuar';
                _progress         = 100;
                _progressLabel    = 'Esperando aprobación';
              });
            }
            return;
          case 'done':
            _pollTimer?.cancel();
            if (mounted) {
              final imgUrl     = api.designImageUrl(designId);
              // El reverso puede tardar un poco más — lo seteamos si el backend ya lo tiene
              final backUrl    = status['image_url_back'] != null
                  ? api.designImageBackUrl(designId)
                  : null;
              setState(() {
                _generating    = false;
                _done          = !_isQueue;
                _imageUrl      = imgUrl;
                _imageUrlBack  = backUrl;
                _statusMsg     = _isQueue
                    ? 'Cola ${_queueDone + 1}/${_queue.length} completada'
                    : '¡Diseño generado!';
                _progress      = 100;
                _progressLabel = 'Completado';
              });
              // Si el reverso aún no está listo, hacer un poll adicional
              if (backUrl == null) _pollBackImage(api, designId);
              context.read<StudioSession>().saveLastGeneration(
                designId:  designId,
                imageUrl:  imgUrl,
                ideaIndex: _ideaIndex ?? 0,
              );
              onDone?.call();
            }
            return;
          case 'error':
            _pollTimer?.cancel();
            if (_isQueue) {
              setState(() => _queueDone++);
              _generateNext();
            } else {
              _setError(status['error'] ?? 'Error desconocido en la generación');
            }
            return;
          default:
            msg   = 'Procesando… ($s)';
            label = s;
            pct   = apiPct > 0 ? apiPct : 10;
        }

        if (mounted) setState(() {
          _statusMsg     = msg;
          _progress      = pct.clamp(0, 99);
          _progressLabel = label;
        });
      } catch (_) {}
    });
  }

  // ── Poll imagen trasera (se genera después del frente) ────────────────

  void _pollBackImage(ApiService api, String designId) {
    int attempts = 0;
    _backPollTimer?.cancel(); // FIX: cancel any previous back-poll timer
    _backPollTimer = Timer.periodic(const Duration(seconds: 6), (t) async {
      attempts++;
      if (attempts > 20 || !mounted) { t.cancel(); _backPollTimer = null; return; }
      try {
        final status = await api.getDesignStatus(designId);
        if (status['image_url_back'] != null) {
          t.cancel();
          _backPollTimer = null;
          if (mounted) setState(() => _imageUrlBack = api.designImageBackUrl(designId));
        }
      } catch (_) {}
    });
  }

  void _setError(String msg) {
    if (!mounted) return;
    _pollTimer?.cancel();
    setState(() {
      _generating = false;
      _error      = true;
      _statusMsg  = msg;
    });
  }

  Future<void> _approveDesign() async {
    if (_designId == null || _approving) return;
    final api = context.read<ApiService>();
    setState(() => _approving = true);
    try {
      await api.approveDesign(_designId!);
      if (!mounted) return;
      setState(() {
        _approving         = false;
        _awaitingApproval  = false;
        _done              = true;
        _statusMsg         = '¡Diseño aprobado — listo para imprimir!';
      });
      context.read<StudioSession>().saveLastGeneration(
        designId:  _designId!,
        imageUrl:  _imageUrl!,
        ideaIndex: _ideaIndex ?? 0,
      );
    } catch (e) {
      if (!mounted) return;
      setState(() => _approving = false);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('No se pudo aprobar: $e')),
      );
    }
  }

  // ── Build ──────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    final title = _isQueue
        ? 'Cola de generación (${_queue.length} diseños)'
        : (_idea?['nombre'] as String? ?? 'Generar diseño');

    return Scaffold(
      appBar: AppBar(
        title: Text(title,
            style: GoogleFonts.spaceGrotesk(
                fontWeight: FontWeight.w700, fontSize: 16)),
        leading: IconButton(
          icon: const Icon(Icons.arrow_back_rounded),
          onPressed: () => Navigator.pop(context),
        ),
        actions: const [_GpuMonitorBadge()],  // FIX 26a
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(20),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [

          // Banner sesión activa
          _SessionResumeBanner(
              bookFilename: context.watch<StudioSession>().bookFilename),
          if (context.watch<StudioSession>().bookFilename != null)
            const SizedBox(height: 12),

          // FIX 7: Barra de progreso de cola
          if (_isQueue && _queue.isNotEmpty) ...[
            _QueueProgressBar(
              done:  _queueDone,
              total: _queue.length,
            ),
            const SizedBox(height: 16),
          ],

          // Ficha de la idea actual
          if (_idea != null) ...[
            _IdeaSummaryCard(idea: _idea!, garment: _garment, style: _style),
            const SizedBox(height: 20),
          ],

          // FIX 8: Panel de generación con barra 0-100
          if (_matchLoading) const _StyleMatchingBanner(),
          if (_generating) _GeneratingPanel(
            statusMsg:     _statusMsg,
            pulse:         _pulse,
            progress:      _progress,
            progressLabel: _progressLabel,
          ),

          if (_error) _ErrorPanel(
            message: _statusMsg,
            onRetry: _isQueue ? _generateNext : _generate,
          ),

          // Esperando aprobación — render crudo (fondo blanco) listo
          if (_awaitingApproval && !_isQueue && _imageUrl != null) ...[
            _ResultPanel(
              imageUrl:     _imageUrl!,
              imageUrlBack: _imageUrlBack,
              designId:     _designId!,
              garment:      _garment,
            ),
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: Colors.white.withOpacity(0.04),
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: Colors.white12),
              ),
              child: Row(children: [
                const Icon(Icons.info_outline_rounded, size: 16, color: Colors.white54),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    'Este es el render crudo. Al aprobar se procesa el fondo (transparente) '
                    'para el archivo final de impresión.',
                    style: GoogleFonts.inter(color: Colors.white54, fontSize: 12),
                  ),
                ),
              ]),
            ),
            const SizedBox(height: 16),
            SizedBox(
              width: double.infinity,
              child: ElevatedButton.icon(
                icon: _approving
                    ? const SizedBox(
                        width: 16, height: 16,
                        child: CircularProgressIndicator(strokeWidth: 2, color: Colors.black),
                      )
                    : const Icon(Icons.check_circle_rounded),
                label: Text(_approving ? 'Procesando…' : 'Aprobar diseño'),
                style: ElevatedButton.styleFrom(
                  backgroundColor: const Color(0xFFE8FF47),
                  foregroundColor: Colors.black,
                  padding: const EdgeInsets.symmetric(vertical: 14),
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                  textStyle: GoogleFonts.spaceGrotesk(fontWeight: FontWeight.w700),
                ),
                onPressed: _approving ? null : _approveDesign,
              ),
            ),
            const SizedBox(height: 8),
            SizedBox(
              width: double.infinity,
              child: OutlinedButton.icon(
                icon: const Icon(Icons.refresh_rounded),
                label: const Text('Regenerar en vez de aprobar'),
                style: OutlinedButton.styleFrom(
                  foregroundColor: Colors.white70,
                  side: const BorderSide(color: Colors.white24),
                  padding: const EdgeInsets.symmetric(vertical: 12),
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                ),
                onPressed: _approving ? null : _generate,
              ),
            ),
          ],

          // Resultado individual
          if (_done && !_isQueue && _imageUrl != null) ...[
            // Badge si se aplicó estilo recomendado
            if (_styleAccepted && _styleMatch != null)
              _StyleAppliedBadge(match: _styleMatch!),
            _ResultPanel(
              imageUrl:     _imageUrl!,
              imageUrlBack: _imageUrlBack,
              designId:     _designId!,
              garment:      _garment,
            ),
            const SizedBox(height: 16),
            _ActionsRow(
              onRegenerate: _generate,
              onGoGallery: () => Navigator.pushReplacementNamed(context, '/gallery'),
            ),
          ],

          // Resultados de cola
          if (_isQueue && _queueResults.isNotEmpty) ...[
            const SizedBox(height: 8),
            _QueueResultsPanel(results: _queueResults, garment: _garment),
          ],

          // Cola terminada
          if (_isQueue && _done) ...[
            const SizedBox(height: 16),
            SizedBox(
              width: double.infinity,
              child: ElevatedButton.icon(
                icon: const Icon(Icons.photo_library_rounded),
                label: const Text('Ver galería completa'),
                style: ElevatedButton.styleFrom(
                  backgroundColor: const Color(0xFFE8FF47),
                  foregroundColor: Colors.black,
                  padding: const EdgeInsets.symmetric(vertical: 14),
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                  textStyle: GoogleFonts.spaceGrotesk(fontWeight: FontWeight.w700),
                ),
                onPressed: () => Navigator.pushReplacementNamed(context, '/gallery'),
              ),
            ),
          ],
        ]),
      ),
    );
  }
}

// ── FIX 7: Barra de progreso de la cola ──────────────────────────────────────

class _QueueProgressBar extends StatelessWidget {
  final int done, total;
  const _QueueProgressBar({required this.done, required this.total});

  @override
  Widget build(BuildContext context) {
    final pct = total > 0 ? done / total : 0.0;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFFE8FF47).withOpacity(0.06),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFFE8FF47).withOpacity(0.2)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          const Icon(Icons.queue_rounded, size: 14, color: Color(0xFFE8FF47)),
          const SizedBox(width: 8),
          Text('Cola de generación',
              style: GoogleFonts.spaceGrotesk(
                  color: const Color(0xFFE8FF47), fontWeight: FontWeight.w700, fontSize: 13)),
          const Spacer(),
          Text('$done / $total',
              style: GoogleFonts.spaceGrotesk(
                  color: const Color(0xFFE8FF47), fontWeight: FontWeight.w800, fontSize: 14)),
        ]),
        const SizedBox(height: 8),
        ClipRRect(
          borderRadius: BorderRadius.circular(6),
          child: LinearProgressIndicator(
            value: pct.clamp(0.0, 1.0),
            backgroundColor: Colors.white10,
            valueColor: const AlwaysStoppedAnimation(Color(0xFFE8FF47)),
            minHeight: 6,
          ),
        ),
      ]),
    );
  }
}

// ── FIX 7: Resultados de cola ─────────────────────────────────────────────────

class _QueueResultsPanel extends StatelessWidget {
  final List<Map<String, dynamic>> results;
  final String garment;
  const _QueueResultsPanel({required this.results, required this.garment});

  @override
  Widget build(BuildContext context) {
    final api = context.read<ApiService>();
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text('✅ Completados (${results.length})',
          style: GoogleFonts.spaceGrotesk(
              fontSize: 13, fontWeight: FontWeight.w700, color: const Color(0xFF00FF87))),
      const SizedBox(height: 10),
      ...results.map((r) {
        final designId = r['design_id'] as String? ?? '';
        final idea     = r['idea']      as Map<String, dynamic>? ?? {};
        final nombre   = idea['nombre'] as String? ?? 'Diseño';
        return Container(
          margin: const EdgeInsets.only(bottom: 10),
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: const Color(0xFF1A1A1A),
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: Colors.white10),
          ),
          child: Row(children: [
            ClipRRect(
              borderRadius: BorderRadius.circular(8),
              child: CachedNetworkImage(
                imageUrl: api.designImageUrl(designId),
                httpHeaders: api.imageAuthHeaders,
                width: 60, height: 60, fit: BoxFit.cover,
                placeholder: (_, __) => Container(
                  width: 60, height: 60, color: const Color(0xFF141414),
                  child: const Center(child: CircularProgressIndicator(strokeWidth: 2,
                      valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)))),
                ),
                errorWidget: (_, __, ___) => Container(
                  width: 60, height: 60, color: const Color(0xFF141414),
                  child: const Icon(Icons.broken_image_rounded, color: Colors.white24, size: 24),
                ),
              ),
            ),
            const SizedBox(width: 12),
            Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(nombre, style: GoogleFonts.spaceGrotesk(
                  color: Colors.white, fontWeight: FontWeight.w600, fontSize: 13)),
              Text('$garment · ${idea['tipo'] ?? ''}',
                  style: const TextStyle(color: Colors.white38, fontSize: 11)),
            ])),
            const Icon(Icons.check_circle_rounded, color: Color(0xFF00FF87), size: 20),
          ]),
        );
      }),
    ]);
  }
}

// ── Ficha resumen de la idea ──────────────────────────────────────────────────

class _IdeaSummaryCard extends StatelessWidget {
  final Map<String, dynamic> idea;
  final String garment, style;
  const _IdeaSummaryCard(
      {required this.idea, required this.garment, required this.style});

  @override
  Widget build(BuildContext context) {
    final paleta = (idea['paleta'] as List?)?.cast<String>() ?? [];
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: const Color(0xFF1A1A1A),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: Colors.white10),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
            decoration: BoxDecoration(
              color: const Color(0xFF7C5CFC).withOpacity(0.2),
              borderRadius: BorderRadius.circular(8),
            ),
            child: Text(idea['tipo'] ?? '',
                style: const TextStyle(
                    color: Color(0xFF7C5CFC),
                    fontSize: 11,
                    fontWeight: FontWeight.w700)),
          ),
          const SizedBox(width: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
            decoration: BoxDecoration(
              color: const Color(0xFFE8FF47).withOpacity(0.12),
              borderRadius: BorderRadius.circular(8),
            ),
            child: Text('$garment · $style',
                style: const TextStyle(
                    color: Color(0xFFE8FF47),
                    fontSize: 11,
                    fontWeight: FontWeight.w600)),
          ),
        ]),
        const SizedBox(height: 10),
        Text(idea['descripcion'] ?? '',
            style: const TextStyle(color: Colors.white70, fontSize: 13)),
        if (paleta.isNotEmpty) ...[
          const SizedBox(height: 10),
          Row(children: [
            const Text('Paleta: ',
                style: TextStyle(color: Colors.white38, fontSize: 11)),
            ...paleta.take(6).map((hex) {
              Color c;
              try {
                c = Color(int.parse('FF${hex.replaceAll('#', '')}', radix: 16));
              } catch (_) {
                c = Colors.grey;
              }
              return Container(
                width: 18, height: 18,
                margin: const EdgeInsets.only(right: 5),
                decoration: BoxDecoration(
                    color: c, shape: BoxShape.circle,
                    border: Border.all(color: Colors.white12)),
              );
            }),
          ]),
        ],
        if (idea['prompt_en'] != null) ...[
          const SizedBox(height: 10),
          const Divider(color: Colors.white10),
          const SizedBox(height: 6),
          Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            const Icon(Icons.code_rounded, size: 12, color: Colors.white24),
            const SizedBox(width: 6),
            Expanded(
              child: Text(idea['prompt_en'] as String,
                  style: const TextStyle(
                      color: Colors.white38, fontSize: 11, fontFamily: 'monospace'),
                  maxLines: 3, overflow: TextOverflow.ellipsis),
            ),
          ]),
        ],
      ]),
    );
  }
}

// ── FIX 8: Panel generando con barra 0-100 ───────────────────────────────────

class _GeneratingPanel extends StatelessWidget {
  final String statusMsg;
  final AnimationController pulse;
  final int    progress;
  final String progressLabel;
  const _GeneratingPanel({
    required this.statusMsg,
    required this.pulse,
    this.progress      = 0,
    this.progressLabel = '',
  });

  @override
  Widget build(BuildContext context) {
    final double pct      = progress.clamp(0, 100) / 100.0;
    final Color  barColor = progress < 40
        ? const Color(0xFF7C5CFC)
        : progress < 80
            ? const Color(0xFF5C9CFC)
            : const Color(0xFF00FF87);
    final String pctDisplay = '${progress.clamp(0, 100)}%';

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(vertical: 32, horizontal: 24),
      decoration: BoxDecoration(
        color: const Color(0xFF7C5CFC).withOpacity(0.06),
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.25)),
      ),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        // Ícono animado + porcentaje grande
        AnimatedBuilder(
          animation: pulse,
          builder: (_, __) => Stack(
            alignment: Alignment.center,
            children: [
              Container(
                width: 88, height: 88,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: const Color(0xFF7C5CFC)
                      .withOpacity(0.06 + pulse.value * 0.06),
                  boxShadow: [
                    BoxShadow(
                      color: barColor.withOpacity(0.18 + pulse.value * 0.22),
                      blurRadius: 28, spreadRadius: 2,
                    )
                  ],
                ),
              ),
              Text(
                pctDisplay,
                style: GoogleFonts.spaceGrotesk(
                  fontSize: progress >= 100 ? 22 : 26,
                  fontWeight: FontWeight.w800,
                  color: barColor,
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 20),

        // FIX 8: Barra de progreso lineal 0-100
        Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
            Text(
              progressLabel.isNotEmpty ? progressLabel : 'Procesando…',
              style: const TextStyle(
                  color: Colors.white60, fontSize: 11, fontWeight: FontWeight.w600),
            ),
            Text(
              pctDisplay,
              style: TextStyle(
                  color: barColor, fontSize: 11, fontWeight: FontWeight.w700),
            ),
          ]),
          const SizedBox(height: 6),
          ClipRRect(
            borderRadius: BorderRadius.circular(6),
            child: AnimatedContainer(
              duration: const Duration(milliseconds: 400),
              height: 8,
              child: LinearProgressIndicator(
                value: pct,
                backgroundColor: Colors.white.withOpacity(0.08),
                valueColor: AlwaysStoppedAnimation(barColor),
                minHeight: 8,
              ),
            ),
          ),
        ]),
        const SizedBox(height: 16),
        Text(statusMsg,
            style: const TextStyle(color: Colors.white54, fontSize: 13),
            textAlign: TextAlign.center),
        const SizedBox(height: 20),
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
          decoration: BoxDecoration(
            color: Colors.white.withOpacity(0.04),
            borderRadius: BorderRadius.circular(10),
          ),
          child: const Row(mainAxisSize: MainAxisSize.min, children: [
            Icon(Icons.schedule_rounded, size: 14, color: Colors.white38),
            SizedBox(width: 6),
            Text('Flux tarda aprox. 1–3 minutos por imagen',
                style: TextStyle(color: Colors.white38, fontSize: 11)),
          ]),
        ),
      ]),
    );
  }
}

// ── Panel de error ────────────────────────────────────────────────────────────

class _ErrorPanel extends StatelessWidget {
  final String message;
  final VoidCallback onRetry;
  const _ErrorPanel({required this.message, required this.onRetry});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(24),
      decoration: BoxDecoration(
        color: const Color(0xFFFF4757).withOpacity(0.06),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFFFF4757).withOpacity(0.3)),
      ),
      child: Column(children: [
        const Icon(Icons.error_outline_rounded,
            size: 40, color: Color(0xFFFF4757)),
        const SizedBox(height: 12),
        Text('Error en la generación',
            style: GoogleFonts.spaceGrotesk(
                fontSize: 16, fontWeight: FontWeight.w700,
                color: const Color(0xFFFF4757))),
        const SizedBox(height: 8),
        Text(message,
            style: const TextStyle(color: Colors.white54, fontSize: 12),
            textAlign: TextAlign.center),
        const SizedBox(height: 20),
        ElevatedButton.icon(
          icon: const Icon(Icons.refresh_rounded, size: 16),
          label: const Text('Reintentar'),
          style: ElevatedButton.styleFrom(
            backgroundColor: const Color(0xFFFF4757),
            foregroundColor: Colors.white,
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          ),
          onPressed: onRetry,
        ),
      ]),
    );
  }
}

// ── Panel de resultado ────────────────────────────────────────────────────────

class _ResultPanel extends StatefulWidget {
  final String imageUrl, designId, garment;
  final String? imageUrlBack;
  const _ResultPanel({
    required this.imageUrl,
    required this.designId,
    required this.garment,
    this.imageUrlBack,
  });
  @override
  State<_ResultPanel> createState() => _ResultPanelState();
}

class _ResultPanelState extends State<_ResultPanel> {
  bool _showBack = false;

  @override
  Widget build(BuildContext context) {
    final hasBack    = widget.imageUrlBack != null;
    final activeUrl  = _showBack ? widget.imageUrlBack! : widget.imageUrl;

    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(children: [
        const Text('✅', style: TextStyle(fontSize: 16)),
        const SizedBox(width: 8),
        Text('Diseño generado',
            style: GoogleFonts.spaceGrotesk(
                fontSize: 15, fontWeight: FontWeight.w700,
                color: const Color(0xFF00FF87))),
        const Spacer(),
        // Toggle frente / reverso
        if (hasBack)
          Container(
            decoration: BoxDecoration(
              color: Colors.white.withOpacity(0.05),
              borderRadius: BorderRadius.circular(20),
              border: Border.all(color: Colors.white12),
            ),
            child: Row(mainAxisSize: MainAxisSize.min, children: [
              _SideTab(label: 'Frente', active: !_showBack,
                  onTap: () => setState(() => _showBack = false)),
              _SideTab(label: 'Reverso', active: _showBack,
                  onTap: () => setState(() => _showBack = true)),
            ]),
          )
        else if (!hasBack)
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
            decoration: BoxDecoration(
              color: Colors.white.withOpacity(0.04),
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: Colors.white10),
            ),
            child: Row(mainAxisSize: MainAxisSize.min, children: [
              const SizedBox(
                  width: 10, height: 10,
                  child: CircularProgressIndicator(
                      strokeWidth: 1.5,
                      valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)))),
              const SizedBox(width: 6),
              const Text('Generando reverso…',
                  style: TextStyle(color: Colors.white38, fontSize: 10)),
            ]),
          ),
      ]),
      const SizedBox(height: 12),

      // Imagen con animación de crossfade
      AnimatedSwitcher(
        duration: const Duration(milliseconds: 300),
        child: ClipRRect(
          key: ValueKey(activeUrl),
          borderRadius: BorderRadius.circular(16),
          child: CachedNetworkImage(
            imageUrl: activeUrl,
            httpHeaders: const {},
            fit: BoxFit.contain,
            width: double.infinity,
            placeholder: (_, __) => Container(
              height: 300, color: const Color(0xFF1A1A1A),
              child: const Center(child: CircularProgressIndicator(
                  valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)))),
            ),
            errorWidget: (_, __, ___) => Container(
              height: 200, color: const Color(0xFF1A1A1A),
              child: const Center(child: Column(mainAxisSize: MainAxisSize.min, children: [
                Icon(Icons.broken_image_rounded, color: Colors.white24, size: 40),
                SizedBox(height: 8),
                Text('No se pudo cargar la imagen',
                    style: TextStyle(color: Colors.white38, fontSize: 12)),
              ])),
            ),
          ),
        ),
      ),
      const SizedBox(height: 10),

      // Miniaturas frente + reverso si ambas están listas
      if (hasBack)
        Row(children: [
          _ThumbImage(
            url: widget.imageUrl, label: 'Frente',
            active: !_showBack,
            onTap: () => setState(() => _showBack = false),
          ),
          const SizedBox(width: 8),
          _ThumbImage(
            url: widget.imageUrlBack!, label: 'Reverso',
            active: _showBack,
            onTap: () => setState(() => _showBack = true),
          ),
        ]),

      const SizedBox(height: 6),
      Text('ID: ${widget.designId}',
          style: const TextStyle(
              color: Colors.white24, fontSize: 10, fontFamily: 'monospace')),
    ]);
  }
}

class _SideTab extends StatelessWidget {
  final String label;
  final bool active;
  final VoidCallback onTap;
  const _SideTab({required this.label, required this.active, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 180),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
        decoration: BoxDecoration(
          color: active ? const Color(0xFF7C5CFC) : Colors.transparent,
          borderRadius: BorderRadius.circular(20),
        ),
        child: Text(label,
            style: TextStyle(
              color: active ? Colors.white : Colors.white38,
              fontSize: 12,
              fontWeight: active ? FontWeight.w700 : FontWeight.w400,
            )),
      ),
    );
  }
}

class _ThumbImage extends StatelessWidget {
  final String url, label;
  final bool active;
  final VoidCallback onTap;
  const _ThumbImage(
      {required this.url, required this.label,
       required this.active, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 180),
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(10),
          border: Border.all(
            color: active
                ? const Color(0xFF7C5CFC)
                : Colors.white12,
            width: active ? 2 : 1,
          ),
        ),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(9),
          child: CachedNetworkImage(
            imageUrl: url,
            httpHeaders: const {},
            width: 64, height: 64,
            fit: BoxFit.cover,
            placeholder: (_, __) => Container(
                width: 64, height: 64, color: const Color(0xFF1A1A1A),
                child: const Center(child: CircularProgressIndicator(
                    strokeWidth: 1.5,
                    valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC))))),
            errorWidget: (_, __, ___) => Container(
                width: 64, height: 64, color: const Color(0xFF1A1A1A),
                child: const Icon(Icons.broken_image_rounded,
                    color: Colors.white24, size: 20)),
          ),
        ),
      ),
    );
  }
}

// ── Acciones post-generación ──────────────────────────────────────────────────

class _ActionsRow extends StatelessWidget {
  final VoidCallback onRegenerate, onGoGallery;
  const _ActionsRow({required this.onRegenerate, required this.onGoGallery});

  @override
  Widget build(BuildContext context) {
    return Row(children: [
      Expanded(
        child: OutlinedButton.icon(
          icon: const Icon(Icons.refresh_rounded, size: 16),
          label: const Text('Regenerar'),
          style: OutlinedButton.styleFrom(
            foregroundColor: Colors.white60,
            side: const BorderSide(color: Colors.white12),
            padding: const EdgeInsets.symmetric(vertical: 12),
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          ),
          onPressed: onRegenerate,
        ),
      ),
      const SizedBox(width: 12),
      Expanded(
        flex: 2,
        child: ElevatedButton.icon(
          icon: const Icon(Icons.photo_library_rounded, size: 16),
          label: const Text('Ver galería'),
          style: ElevatedButton.styleFrom(
            backgroundColor: const Color(0xFFE8FF47),
            foregroundColor: Colors.black,
            padding: const EdgeInsets.symmetric(vertical: 12),
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
            textStyle: GoogleFonts.spaceGrotesk(fontWeight: FontWeight.w700, fontSize: 14),
          ),
          onPressed: onGoGallery,
        ),
      ),
    ]);
  }
}

// ── Banner de sesión guardada ─────────────────────────────────────────────────

class _SessionResumeBanner extends StatelessWidget {
  final String? bookFilename;
  const _SessionResumeBanner({this.bookFilename});

  @override
  Widget build(BuildContext context) {
    if (bookFilename == null) return const SizedBox.shrink();
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
        color: const Color(0xFFE8FF47).withOpacity(0.08),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFFE8FF47).withOpacity(0.3)),
      ),
      child: Row(children: [
        const Text('📚', style: TextStyle(fontSize: 16)),
        const SizedBox(width: 10),
        Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Sesión activa',
              style: GoogleFonts.spaceGrotesk(
                  fontSize: 11, color: const Color(0xFFE8FF47),
                  fontWeight: FontWeight.w700, letterSpacing: 0.5)),
          Text(bookFilename!,
              style: const TextStyle(color: Colors.white54, fontSize: 11),
              overflow: TextOverflow.ellipsis),
        ])),
        TextButton(
          onPressed: () => Navigator.pop(context),
          style: TextButton.styleFrom(
            foregroundColor: const Color(0xFFE8FF47),
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
            textStyle: GoogleFonts.spaceGrotesk(fontSize: 12, fontWeight: FontWeight.w700),
          ),
          child: const Text('← Volver'),
        ),
      ]),
    );
  }
}

// ── GPU Monitor Badge — FIX 26a ───────────────────────────────────────────────
// Mismo widget que en design_studio_screen. Muestra qué modelo ocupa la GPU.

class _GpuMonitorBadge extends StatefulWidget {
  const _GpuMonitorBadge();

  @override
  State<_GpuMonitorBadge> createState() => _GpuMonitorBadgeState();
}

class _GpuMonitorBadgeState extends State<_GpuMonitorBadge> {
  Timer?  _timer;
  String? _label;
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
        final short = (ol['loaded_model'] as String).split(':').first;
        newLabel = short;
        newColor = const Color(0xFF7C5CFC);
        newIcon  = '🧠';
      } else if ((cy['queue_running'] as int? ?? 0) > 0) {
        newLabel = 'Flux';
        newColor = const Color(0xFF00D2FF);
        newIcon  = '🎨';
      }

      if (mounted) {
        setState(() {
          _label = newLabel;
          _color = newColor;
          _icon  = newIcon;
        });
      }
    } catch (_) {}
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

// ── Banner: buscando estilo recomendado ───────────────────────────────────────

class _StyleMatchingBanner extends StatelessWidget {
  const _StyleMatchingBanner();
  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
        color: const Color(0xFF7C5CFC).withOpacity(0.08),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.25)),
      ),
      child: Row(children: [
        const SizedBox(width: 16, height: 16,
            child: CircularProgressIndicator(strokeWidth: 2,
                valueColor: AlwaysStoppedAnimation(Color(0xFF7C5CFC)))),
        const SizedBox(width: 10),
        Text('Buscando el estilo más compatible…',
            style: GoogleFonts.spaceGrotesk(
                color: const Color(0xFF7C5CFC), fontSize: 12,
                fontWeight: FontWeight.w600)),
      ]),
    );
  }
}

// ── Badge: estilo recomendado aplicado ────────────────────────────────────────

class _StyleAppliedBadge extends StatelessWidget {
  final Map<String, dynamic> match;
  const _StyleAppliedBadge({required this.match});
  @override
  Widget build(BuildContext context) {
    final name  = match['style_name'] as String? ?? 'Estilo personalizado';
    final score = match['score']      as int?    ?? 0;
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
        color: const Color(0xFF7C5CFC).withOpacity(0.1),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.35)),
      ),
      child: Row(children: [
        const Text('🧠', style: TextStyle(fontSize: 14)),
        const SizedBox(width: 8),
        Expanded(child: Text(
          'Estilo aplicado: $name ($score% match)',
          style: GoogleFonts.spaceGrotesk(
              color: const Color(0xFF7C5CFC), fontSize: 12,
              fontWeight: FontWeight.w600),
        )),
      ]),
    );
  }
}

// ── Dialog: recomendación de estilo ──────────────────────────────────────────

class _StyleRecommendationDialog extends StatelessWidget {
  final Map<String, dynamic> match;
  const _StyleRecommendationDialog({required this.match});

  @override
  Widget build(BuildContext context) {
    final name   = match['style_name'] as String? ?? 'Estilo personalizado';
    final score  = match['score']      as int?    ?? 0;
    final reason = match['reason']     as String? ?? '';
    final ranked = (match['ranked']    as List?)?.cast<Map<String, dynamic>>() ?? [];

    return Dialog(
      backgroundColor: const Color(0xFF1A1A1A),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start,
            children: [
          // Header
          Row(children: [
            Container(
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(
                color: const Color(0xFF7C5CFC).withOpacity(0.15),
                shape: BoxShape.circle,
              ),
              child: const Text('🧠', style: TextStyle(fontSize: 20)),
            ),
            const SizedBox(width: 12),
            Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('Estilo recomendado',
                  style: GoogleFonts.spaceGrotesk(
                      color: Colors.white, fontWeight: FontWeight.w800, fontSize: 15)),
              Text('Basado en tu idea de diseño',
                  style: const TextStyle(color: Colors.white38, fontSize: 11)),
            ])),
          ]),
          const SizedBox(height: 20),

          // Card del mejor match
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: const Color(0xFF7C5CFC).withOpacity(0.1),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: const Color(0xFF7C5CFC).withOpacity(0.4)),
            ),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                Expanded(child: Text(name,
                    style: GoogleFonts.spaceGrotesk(
                        color: Colors.white, fontWeight: FontWeight.w700, fontSize: 14))),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                  decoration: BoxDecoration(
                    color: _scoreColor(score).withOpacity(0.2),
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: _scoreColor(score).withOpacity(0.5)),
                  ),
                  child: Text('$score% match',
                      style: TextStyle(color: _scoreColor(score), fontSize: 11,
                          fontWeight: FontWeight.w700)),
                ),
              ]),
              if (reason.isNotEmpty) ...[
                const SizedBox(height: 6),
                Text(reason,
                    style: const TextStyle(color: Colors.white60, fontSize: 12, height: 1.4)),
              ],
            ]),
          ),

          // Otros estilos (ranking)
          if (ranked.length > 1) ...[
            const SizedBox(height: 14),
            Text('Otros estilos evaluados',
                style: GoogleFonts.spaceGrotesk(
                    color: Colors.white38, fontSize: 10,
                    letterSpacing: 1.2, fontWeight: FontWeight.w700)),
            const SizedBox(height: 8),
            ...ranked.skip(1).take(3).map((r) {
              final s = r['score'] as int? ?? 0;
              return Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Row(children: [
                  Expanded(child: Text(r['style_name'] as String? ?? '',
                      style: const TextStyle(color: Colors.white54, fontSize: 12))),
                  Text('$s%',
                      style: TextStyle(color: _scoreColor(s), fontSize: 11,
                          fontWeight: FontWeight.w600)),
                ]),
              );
            }),
          ],
          const SizedBox(height: 20),

          // Botones
          Row(children: [
            Expanded(child: OutlinedButton(
              onPressed: () => Navigator.pop(context, 'skip'),
              style: OutlinedButton.styleFrom(
                foregroundColor: Colors.white38,
                side: const BorderSide(color: Colors.white12),
                padding: const EdgeInsets.symmetric(vertical: 11),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
              ),
              child: const Text('Sin estilo', style: TextStyle(fontSize: 12)),
            )),
            const SizedBox(width: 10),
            Expanded(flex: 2, child: ElevatedButton(
              onPressed: () => Navigator.pop(context, 'use'),
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF7C5CFC),
                foregroundColor: Colors.white,
                padding: const EdgeInsets.symmetric(vertical: 11),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
              ),
              child: Text('Usar $name',
                  style: GoogleFonts.spaceGrotesk(
                      fontWeight: FontWeight.w700, fontSize: 12),
                  overflow: TextOverflow.ellipsis),
            )),
          ]),
        ]),
      ),
    );
  }

  Color _scoreColor(int score) {
    if (score >= 80) return const Color(0xFF00FF87);
    if (score >= 60) return const Color(0xFFE8FF47);
    return Colors.white38;
  }
}
