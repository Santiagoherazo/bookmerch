import 'dart:async';
import 'dart:math';
import 'package:flutter/material.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:provider/provider.dart';
import '../services/api_service.dart';

// ─── Modelos ─────────────────────────────────────────────────────────────────

enum ServiceStatus { checking, online, degraded, offline }

class ServiceInfo {
  final String id, name, icon, description;
  final Color color;
  ServiceStatus status;
  String? detail;
  int? latencyMs;
  ServiceInfo({required this.id, required this.name, required this.icon,
      required this.description, required this.color,
      this.status = ServiceStatus.checking, this.detail, this.latencyMs});
}

class GpuSnapshot {
  final String? ollamaModel;
  final int ollamaVramMb;
  final int comfyPending, comfyRunning;
  final String? comfyTask;
  final int gpuTotal, gpuUsed, gpuFree;
  final bool ollamaRunning, comfyRunning2;
  final List<String> models;

  const GpuSnapshot({
    this.ollamaModel, this.ollamaVramMb = 0,
    this.comfyPending = 0, this.comfyRunning = 0, this.comfyTask,
    this.gpuTotal = 0, this.gpuUsed = 0, this.gpuFree = 0,
    this.ollamaRunning = false, this.comfyRunning2 = false,
    this.models = const [],
  });

  factory GpuSnapshot.fromJson(Map<String, dynamic> j) {
    final ol = (j['ollama'] as Map?) ?? {};
    final cy = (j['comfyui'] as Map?) ?? {};
    final gp = (j['gpu'] as Map?) ?? {};
    return GpuSnapshot(
      ollamaModel:  ol['loaded_model'] as String?,
      ollamaVramMb: (ol['vram_used_mb'] as num?)?.toInt() ?? 0,
      ollamaRunning: ol['running'] == true,
      models: List<String>.from(ol['models_available'] ?? []),
      comfyPending:  (cy['queue_pending']  as num?)?.toInt() ?? 0,
      comfyRunning:  (cy['queue_running']  as num?)?.toInt() ?? 0,
      comfyTask:     cy['current_task'] as String?,
      comfyRunning2: cy['running'] == true,
      gpuTotal: (gp['vram_total_mb'] as num?)?.toInt() ?? 0,
      gpuUsed:  (gp['vram_used_mb']  as num?)?.toInt() ?? 0,
      gpuFree:  (gp['vram_free_mb']  as num?)?.toInt() ?? 0,
    );
  }

  String get gpuOwner {
    if (ollamaModel != null) return 'Ollama';
    if (comfyRunning > 0 || comfyTask != null) return 'ComfyUI';
    return 'Libre';
  }

  double get vramFraction => gpuTotal > 0 ? gpuUsed / gpuTotal : 0;
}

// ─── Pantalla ─────────────────────────────────────────────────────────────────

class ServicesScreen extends StatefulWidget {
  const ServicesScreen({super.key});
  @override
  State<ServicesScreen> createState() => _ServicesScreenState();
}

class _ServicesScreenState extends State<ServicesScreen>
    with SingleTickerProviderStateMixin {
  late AnimationController _pulse;
  Timer? _serviceTimer;
  Timer? _gpuTimer;
  bool _isRefreshing = false;

  GpuSnapshot _gpu = const GpuSnapshot();

  // Historial VRAM para mini-gráfica (30 puntos)
  final List<double> _vramHistory = List.filled(30, 0);

  // Ideas stats
  Map<String, dynamic> _ideaStats = {};

  final List<ServiceInfo> _services = [
    ServiceInfo(id: 'backend', name: 'Backend API',    icon: '⚡', description: 'FastAPI — Lógica principal',        color: const Color(0xFFE8FF47)),
    ServiceInfo(id: 'redis',   name: 'Redis',          icon: '🗄️', description: 'Cola de trabajos y caché',         color: const Color(0xFFFF6B35)),
    ServiceInfo(id: 'ollama',  name: 'Ollama LLM',     icon: '🧠', description: 'Análisis de libros y prompts',     color: const Color(0xFF7C5CFC)),
    ServiceInfo(id: 'comfyui', name: 'ComfyUI',        icon: '🎨', description: 'Generación de imágenes IA',        color: const Color(0xFF00D2FF)),
    ServiceInfo(id: 'worker',  name: 'GPU Worker',     icon: '🔥', description: 'Procesamiento de trabajos',        color: const Color(0xFFFF4757)),
  ];

  @override
  void initState() {
    super.initState();
    _pulse = AnimationController(vsync: this, duration: const Duration(milliseconds: 1500))
      ..repeat(reverse: true);
    _checkAll();
    _pollGpu();
    _loadIdeaStats();
    _serviceTimer = Timer.periodic(const Duration(seconds: 30), (_) => _checkAll());
    _gpuTimer     = Timer.periodic(const Duration(seconds: 5),  (_) => _pollGpu());
  }

  @override
  void dispose() {
    _pulse.dispose();
    _serviceTimer?.cancel();
    _gpuTimer?.cancel();
    super.dispose();
  }

  Future<void> _pollGpu() async {
    if (!mounted) return;
    final api = context.read<ApiService>();
    final data = await api.gpuStatus();
    if (!mounted) return;
    setState(() {
      _gpu = GpuSnapshot.fromJson(data);
      _vramHistory.removeAt(0);
      _vramHistory.add(_gpu.vramFraction);
    });
  }

  Future<void> _loadIdeaStats() async {
    final api = context.read<ApiService>();
    final stats = await api.ideaStats();
    if (mounted) setState(() => _ideaStats = stats);
  }

  Future<void> _checkAll() async {
    if (!mounted) return;
    setState(() => _isRefreshing = true);
    final api = context.read<ApiService>();
    await Future.wait(_services.map((s) => _checkService(api, s)));
    if (mounted) setState(() => _isRefreshing = false);
  }

  Future<void> _checkService(ApiService api, ServiceInfo svc) async {
    final sw = Stopwatch()..start();
    try {
      ServiceStatus status;
      String? detail;
      switch (svc.id) {
        case 'backend':
          final h = await api.healthDeep();
          sw.stop();
          status = h['status'] == 'ok' ? ServiceStatus.online : ServiceStatus.degraded;
          detail = h['status'] == 'ok' ? 'Todas las conexiones OK' : 'Degradado — revisar dependencias';
          break;
        case 'redis':
          final h = await api.healthDeep();
          sw.stop();
          final ok = h['redis'] == true;
          status = ok ? ServiceStatus.online : ServiceStatus.offline;
          detail = ok ? 'Conectado y respondiendo' : 'No responde a PING';
          break;
        case 'ollama':
          final info = await api.ollamaStatus();
          sw.stop();
          final models = (info['models'] as List?)?.length ?? 0;
          status = info['running'] == true ? ServiceStatus.online : ServiceStatus.offline;
          detail = info['running'] == true
              ? "$models modelo${models == 1 ? '' : 's'} disponible${models == 1 ? '' : 's'}"
              : 'Servicio no disponible';
          break;
        case 'comfyui':
          final info = await api.comfyuiStatus();
          sw.stop();
          status = info['running'] == true ? ServiceStatus.online : ServiceStatus.offline;
          final q = info['queue_remaining'] ?? 0;
          detail = info['running'] == true
              ? (q > 0 ? "$q tarea${q == 1 ? '' : 's'} en cola" : 'Listo para generar')
              : 'Servicio no disponible';
          break;
        case 'worker':
          final info = await api.workerStatus();
          sw.stop();
          final p = info['pending'] ?? 0;
          final r = info['processing'] ?? 0;
          final redisOk = info['redis_ok'] ?? true;
          final serverDetail = info['detail'] as String?;
          // Si Redis está offline no marcar worker como OFFLINE sino DEGRADED
          if (!redisOk && info['running'] == false) {
            status = ServiceStatus.degraded;
            detail = serverDetail ?? 'Redis offline — estado indeterminado';
          } else {
            status = info['running'] == true ? ServiceStatus.online : ServiceStatus.offline;
            detail = serverDetail ??
                (info['running'] == true
                    ? "$r activo${r == 1 ? '' : 's'} · $p en cola"
                    : 'Worker detenido');
          }
          break;
        default:
          sw.stop();
          status = ServiceStatus.offline;
          detail = 'Servicio desconocido';
      }
      if (mounted) setState(() {
        svc.status    = status;
        svc.detail    = detail;
        svc.latencyMs = sw.elapsedMilliseconds;
      });
    } catch (e) {
      sw.stop();
      if (mounted) setState(() {
        svc.status = ServiceStatus.offline;
        svc.detail = 'Error de conexión';
        svc.latencyMs = null;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final online = _services.where((s) => s.status == ServiceStatus.online).length;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Monitor de Servicios'),
        actions: [
          if (_isRefreshing)
            const Padding(padding: EdgeInsets.all(16),
                child: SizedBox(width: 18, height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2)))
          else
            IconButton(icon: const Icon(Icons.refresh_rounded), onPressed: () {
              _checkAll(); _pollGpu(); _loadIdeaStats();
            }),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
        children: [
          // ── Resumen general ────────────────────────────────────────────
          _SummaryHeader(online: online, total: _services.length, pulse: _pulse),
          const SizedBox(height: 12),

          // ── Panel GPU en tiempo real ────────────────────────────────────
          _GpuPanel(gpu: _gpu, history: _vramHistory, pulse: _pulse),
          const SizedBox(height: 12),

          // ── Servicios individuales ──────────────────────────────────────
          ..._services.map((svc) => Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: _ServiceCard(
              service: svc,
              pulse: _pulse,
              gpu: _gpu,
              onRefresh: () => _checkService(context.read<ApiService>(), svc),
            ),
          )),
          const SizedBox(height: 4),

          // ── Estadísticas de ideas ───────────────────────────────────────
          if (_ideaStats.isNotEmpty) ...[
            _IdeaStatsPanel(stats: _ideaStats),
          ],
        ],
      ),
    );
  }
}

// ─── Header resumen ───────────────────────────────────────────────────────────

class _SummaryHeader extends StatelessWidget {
  final int online, total;
  final AnimationController pulse;
  const _SummaryHeader({required this.online, required this.total, required this.pulse});

  @override
  Widget build(BuildContext context) {
    final allOk = online == total;
    final c = allOk ? const Color(0xFF00FF87) : online == 0 ? const Color(0xFFFF4757) : const Color(0xFFFFBF00);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
      decoration: BoxDecoration(
        color: c.withOpacity(0.08),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: c.withOpacity(0.3)),
      ),
      child: Row(children: [
        AnimatedBuilder(animation: pulse, builder: (_, __) => Container(
          width: 10, height: 10,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: c.withOpacity(0.4 + pulse.value * 0.6),
            boxShadow: [BoxShadow(color: c.withOpacity(0.5), blurRadius: 6)],
          ),
        )),
        const SizedBox(width: 12),
        Expanded(child: Text(
          allOk ? 'Sistema operativo' : '$online/$total servicios activos',
          style: GoogleFonts.spaceGrotesk(fontWeight: FontWeight.w700, fontSize: 15, color: c),
          maxLines: 2, overflow: TextOverflow.ellipsis, softWrap: true,
        )),
        Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
          Text('$online/$total', style: GoogleFonts.spaceGrotesk(
              fontSize: 22, fontWeight: FontWeight.w800, color: Colors.white)),
          const SizedBox(height: 4),
          ClipRRect(
            borderRadius: BorderRadius.circular(4),
            child: LinearProgressIndicator(
              value: total == 0 ? 0 : online / total,
              backgroundColor: Colors.white12,
              valueColor: AlwaysStoppedAnimation<Color>(c),
              minHeight: 4,
            ),
          ),
        ]),
      ]),
    );
  }
}

// ─── Panel GPU en tiempo real ─────────────────────────────────────────────────

class _GpuPanel extends StatelessWidget {
  final GpuSnapshot gpu;
  final List<double> history;
  final AnimationController pulse;
  const _GpuPanel({required this.gpu, required this.history, required this.pulse});

  @override
  Widget build(BuildContext context) {
    final hasGpu    = gpu.gpuTotal > 0;
    final vramColor = gpu.vramFraction > 0.85
        ? const Color(0xFFFF4757)
        : gpu.vramFraction > 0.6
            ? const Color(0xFFFFBF00)
            : const Color(0xFF00FF87);

    return Container(
      decoration: BoxDecoration(
        color: const Color(0xFF141414),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: Colors.white10),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        // Header
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 14, 16, 10),
          child: Row(children: [
            const Text('🖥️', style: TextStyle(fontSize: 18)),
            const SizedBox(width: 10),
            Text('GPU en Tiempo Real', style: GoogleFonts.spaceGrotesk(
                fontSize: 14, fontWeight: FontWeight.w700, color: Colors.white)),
            const Spacer(),
            _PulsingDot(color: const Color(0xFF00FF87), pulse: pulse),
            const SizedBox(width: 6),
            Text('live', style: TextStyle(color: Colors.white38, fontSize: 11,
                fontWeight: FontWeight.w600)),
          ]),
        ),
        const Divider(color: Colors.white10, height: 1),

        // VRAM bar
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 14, 16, 0),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              Text('VRAM', style: TextStyle(color: Colors.white54, fontSize: 12,
                  fontWeight: FontWeight.w600, letterSpacing: 1)),
              const Spacer(),
              Text(
                hasGpu
                    ? '${gpu.gpuUsed} / ${gpu.gpuTotal} MB  (${(gpu.vramFraction * 100).toStringAsFixed(0)}%)'
                    : 'No detectada',
                style: TextStyle(color: hasGpu ? vramColor : Colors.white24, fontSize: 12,
                    fontWeight: FontWeight.w700),
              ),
            ]),
            const SizedBox(height: 8),
            ClipRRect(
              borderRadius: BorderRadius.circular(6),
              child: LinearProgressIndicator(
                value: gpu.vramFraction.clamp(0, 1),
                backgroundColor: Colors.white10,
                valueColor: AlwaysStoppedAnimation<Color>(
                    hasGpu ? vramColor : Colors.white12),
                minHeight: 10,
              ),
            ),
          ]),
        ),

        // Mini gráfica histórica
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 10, 16, 0),
          child: SizedBox(
            height: 40,
            child: CustomPaint(
              painter: _VramSparkPainter(history, vramColor),
              size: const Size(double.infinity, 40),
            ),
          ),
        ),

        const SizedBox(height: 14),
        const Divider(color: Colors.white10, height: 1),

        // Ollama + ComfyUI en dos columnas
        Padding(
          padding: const EdgeInsets.all(14),
          child: Row(children: [
            Expanded(child: _GpuServiceBlock(
              icon: '🧠',
              label: 'Ollama LLM',
              running: gpu.ollamaRunning,
              color: const Color(0xFF7C5CFC),
              children: [
                if (gpu.ollamaModel != null)
                  _GpuChip(
                    icon: Icons.memory_rounded,
                    label: gpu.ollamaModel!.split(':').first,
                    sub: gpu.ollamaVramMb > 0 ? '${gpu.ollamaVramMb} MB VRAM' : 'En VRAM',
                    color: const Color(0xFF7C5CFC),
                  )
                else if (gpu.ollamaRunning)
                  _GpuChip(
                    icon: Icons.hourglass_empty_rounded,
                    label: 'Sin modelo cargado',
                    sub: gpu.models.isNotEmpty ? '${gpu.models.length} disponibles' : '',
                    color: Colors.white24,
                  )
                else
                  const _GpuChip(
                    icon: Icons.cancel_rounded,
                    label: 'Offline',
                    sub: '',
                    color: Color(0xFFFF4757),
                  ),
                if (gpu.models.isNotEmpty && gpu.ollamaModel == null)
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Text(gpu.models.take(2).join(', '),
                        style: const TextStyle(color: Colors.white24, fontSize: 10),
                        overflow: TextOverflow.ellipsis),
                  ),
              ],
            )),
            const SizedBox(width: 12),
            Expanded(child: _GpuServiceBlock(
              icon: '🎨',
              label: 'ComfyUI',
              running: gpu.comfyRunning2,
              color: const Color(0xFF00D2FF),
              children: [
                if (gpu.comfyRunning > 0)
                  _GpuChip(
                    icon: Icons.electric_bolt_rounded,
                    label: 'Generando',
                    sub: gpu.comfyTask ?? 'Flux en VRAM',
                    color: const Color(0xFF00D2FF),
                  )
                else if (gpu.comfyPending > 0)
                  _GpuChip(
                    icon: Icons.queue_rounded,
                    label: '${gpu.comfyPending} en cola',
                    sub: 'Esperando GPU',
                    color: const Color(0xFFFFBF00),
                  )
                else if (gpu.comfyRunning2)
                  const _GpuChip(
                    icon: Icons.check_circle_outline_rounded,
                    label: 'Listo',
                    sub: 'VRAM libre',
                    color: Color(0xFF00FF87),
                  )
                else
                  const _GpuChip(
                    icon: Icons.cancel_rounded,
                    label: 'Offline',
                    sub: '',
                    color: Color(0xFFFF4757),
                  ),
              ],
            )),
          ]),
        ),
      ]),
    );
  }
}

// ─── Componentes del panel GPU ────────────────────────────────────────────────

class _GpuServiceBlock extends StatelessWidget {
  final String icon, label;
  final bool running;
  final Color color;
  final List<Widget> children;
  const _GpuServiceBlock({required this.icon, required this.label,
      required this.running, required this.color, required this.children});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: color.withOpacity(0.06),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: color.withOpacity(0.2)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Text(icon, style: const TextStyle(fontSize: 14)),
          const SizedBox(width: 6),
          Expanded(child: Text(label, style: GoogleFonts.spaceGrotesk(
              fontSize: 12, fontWeight: FontWeight.w700, color: Colors.white70))),
          Container(
            width: 6, height: 6,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: running ? const Color(0xFF00FF87) : const Color(0xFFFF4757),
            ),
          ),
        ]),
        const SizedBox(height: 10),
        ...children,
      ]),
    );
  }
}

class _GpuChip extends StatelessWidget {
  final IconData icon;
  final String label, sub;
  final Color color;
  const _GpuChip({required this.icon, required this.label, required this.sub, required this.color});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
      decoration: BoxDecoration(
        color: color.withOpacity(0.12),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: color.withOpacity(0.3)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Icon(icon, size: 12, color: color),
          const SizedBox(width: 5),
          Expanded(child: Text(label, style: GoogleFonts.spaceGrotesk(
              fontSize: 11, color: color, fontWeight: FontWeight.w700),
              overflow: TextOverflow.ellipsis)),
        ]),
        if (sub.isNotEmpty) ...[
          const SizedBox(height: 3),
          Text(sub, style: const TextStyle(color: Colors.white38, fontSize: 10),
              overflow: TextOverflow.ellipsis),
        ],
      ]),
    );
  }
}

class _PulsingDot extends StatelessWidget {
  final Color color;
  final AnimationController pulse;
  const _PulsingDot({required this.color, required this.pulse});

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: pulse,
      builder: (_, __) => Container(
        width: 6, height: 6,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          color: color.withOpacity(0.5 + pulse.value * 0.5),
          boxShadow: [BoxShadow(color: color.withOpacity(0.6), blurRadius: 4)],
        ),
      ),
    );
  }
}

// ─── Sparkline VRAM ───────────────────────────────────────────────────────────

class _VramSparkPainter extends CustomPainter {
  final List<double> data;
  final Color color;
  const _VramSparkPainter(this.data, this.color);

  @override
  void paint(Canvas canvas, Size size) {
    if (data.isEmpty) return;
    final paint = Paint()
      ..color = color.withOpacity(0.7)
      ..strokeWidth = 1.5
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round;

    final fillPaint = Paint()
      ..shader = LinearGradient(
        begin: Alignment.topCenter, end: Alignment.bottomCenter,
        colors: [color.withOpacity(0.25), color.withOpacity(0)],
      ).createShader(Rect.fromLTWH(0, 0, size.width, size.height))
      ..style = PaintingStyle.fill;

    final step = size.width / (data.length - 1).clamp(1, 1000);
    final path  = Path();
    final fill  = Path();

    for (int i = 0; i < data.length; i++) {
      final x = i * step;
      final y = size.height - data[i].clamp(0, 1) * size.height;
      if (i == 0) { path.moveTo(x, y); fill.moveTo(x, size.height); fill.lineTo(x, y); }
      else         { path.lineTo(x, y); fill.lineTo(x, y); }
    }

    fill.lineTo((data.length - 1) * step, size.height);
    fill.close();

    canvas.drawPath(fill, fillPaint);
    canvas.drawPath(path, paint);
  }

  @override
  bool shouldRepaint(_VramSparkPainter old) => true;
}

// ─── Tarjeta de servicio ──────────────────────────────────────────────────────

class _ServiceCard extends StatelessWidget {
  final ServiceInfo service;
  final AnimationController pulse;
  final GpuSnapshot gpu;
  final VoidCallback onRefresh;
  const _ServiceCard({required this.service, required this.pulse,
      required this.gpu, required this.onRefresh});

  Color get _sc => switch (service.status) {
    ServiceStatus.online   => const Color(0xFF00FF87),
    ServiceStatus.degraded => const Color(0xFFFFBF00),
    ServiceStatus.offline  => const Color(0xFFFF4757),
    ServiceStatus.checking => Colors.white38,
  };

  String get _sl => switch (service.status) {
    ServiceStatus.online   => 'ONLINE',
    ServiceStatus.degraded => 'DEGRADED',
    ServiceStatus.offline  => 'OFFLINE',
    ServiceStatus.checking => 'CHECKING',
  };

  // Extra context line for Ollama/ComfyUI based on live GPU data
  String? _liveDetail() {
    if (service.id == 'ollama' && gpu.ollamaRunning) {
      if (gpu.ollamaModel != null) return '🔴 ${gpu.ollamaModel} en VRAM (${gpu.ollamaVramMb} MB)';
    }
    if (service.id == 'comfyui' && gpu.comfyRunning2) {
      if (gpu.comfyRunning > 0) return '⚡ Generando imagen con Flux…';
      if (gpu.comfyPending > 0) return '⏳ ${gpu.comfyPending} en cola';
    }
    return null;
  }

  @override
  Widget build(BuildContext context) {
    final live = _liveDetail();
    return Container(
      decoration: BoxDecoration(
        color: const Color(0xFF1A1A1A),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: _sc.withOpacity(
            service.status == ServiceStatus.checking ? 0.15 : 0.25)),
      ),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Row(children: [
          Container(
            width: 48, height: 48,
            decoration: BoxDecoration(
              color: service.color.withOpacity(0.12),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: service.color.withOpacity(0.25)),
            ),
            child: Center(child: Text(service.icon, style: const TextStyle(fontSize: 22))),
          ),
          const SizedBox(width: 14),
          Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              Text(service.name, style: GoogleFonts.spaceGrotesk(
                  fontWeight: FontWeight.w700, fontSize: 15, color: Colors.white)),
              const SizedBox(width: 8),
              _StatusBadge(label: _sl, color: _sc,
                  isChecking: service.status == ServiceStatus.checking, pulse: pulse),
            ]),
            const SizedBox(height: 3),
            Text(service.description, style: const TextStyle(color: Colors.white38, fontSize: 12)),
            if (service.detail != null) ...[
              const SizedBox(height: 4),
              Text(service.detail!, style: TextStyle(
                  color: _sc.withOpacity(0.85), fontSize: 12, fontWeight: FontWeight.w500)),
            ],
            // Live info overlay
            if (live != null) ...[
              const SizedBox(height: 4),
              Text(live, style: const TextStyle(color: Colors.white54, fontSize: 11)),
            ],
          ])),
          Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
            GestureDetector(
              onTap: onRefresh,
              child: Container(
                padding: const EdgeInsets.all(6),
                decoration: BoxDecoration(
                  color: Colors.white.withOpacity(0.05),
                  borderRadius: BorderRadius.circular(8),
                ),
                child: const Icon(Icons.refresh_rounded, size: 16, color: Colors.white38),
              ),
            ),
            if (ApiService.logServices.contains(service.id)) ...[
              const SizedBox(height: 6),
              GestureDetector(
                onTap: () => _showLogSheet(context, service.id, service.name),
                child: Container(
                  padding: const EdgeInsets.all(6),
                  decoration: BoxDecoration(
                    color: const Color(0xFFE8FF47).withOpacity(0.07),
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: const Color(0xFFE8FF47).withOpacity(0.2)),
                  ),
                  child: const Icon(Icons.terminal_rounded, size: 15, color: Color(0xFFE8FF47)),
                ),
              ),
            ],
            if (service.latencyMs != null) ...[
              const SizedBox(height: 6),
              Text('${service.latencyMs}ms', style: TextStyle(
                color: service.latencyMs! < 200
                    ? const Color(0xFF00FF87)
                    : service.latencyMs! < 800
                        ? const Color(0xFFFFBF00)
                        : const Color(0xFFFF4757),
                fontSize: 11, fontWeight: FontWeight.w600,
              )),
            ],
          ]),
        ]),
      ),
    );
  }
}

class _StatusBadge extends StatelessWidget {
  final String label;
  final Color color;
  final bool isChecking;
  final AnimationController pulse;
  const _StatusBadge({required this.label, required this.color,
      required this.isChecking, required this.pulse});

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: pulse,
      builder: (_, __) {
        final op = isChecking ? 0.4 + pulse.value * 0.6 : 1.0;
        return Container(
          padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
          decoration: BoxDecoration(
            color: color.withOpacity(op * 0.15),
            borderRadius: BorderRadius.circular(6),
            border: Border.all(color: color.withOpacity(op * 0.4)),
          ),
          child: Text(label, style: GoogleFonts.spaceGrotesk(
              fontSize: 10, fontWeight: FontWeight.w700,
              color: color.withOpacity(op), letterSpacing: 0.5)),
        );
      },
    );
  }
}

// ─── Panel de estadísticas de ideas ──────────────────────────────────────────

class _IdeaStatsPanel extends StatelessWidget {
  final Map<String, dynamic> stats;
  const _IdeaStatsPanel({required this.stats});

  @override
  Widget build(BuildContext context) {
    final topSel = (stats['top_selected'] as List?) ?? [];
    final topGen = (stats['top_generated'] as List?) ?? [];
    final typeSel = (stats['types_selected'] as Map<String, dynamic>?) ?? {};
    final totalGen = stats['total_generated'] ?? 0;
    final totalSel = stats['total_selected'] ?? 0;

    return Container(
      decoration: BoxDecoration(
        color: const Color(0xFF141414),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: Colors.white10),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 14, 16, 10),
          child: Row(children: [
            const Text('📊', style: TextStyle(fontSize: 18)),
            const SizedBox(width: 10),
            Text('Aprendizaje de Ideas', style: GoogleFonts.spaceGrotesk(
                fontSize: 14, fontWeight: FontWeight.w700, color: Colors.white)),
            const Spacer(),
            _StatPill('$totalGen generadas', const Color(0xFF7C5CFC)),
            const SizedBox(width: 8),
            _StatPill('$totalSel seleccionadas', const Color(0xFFE8FF47)),
          ]),
        ),
        const Divider(color: Colors.white10, height: 1),
        if (topSel.isNotEmpty) ...[
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
            child: Text('🏆 IDEAS MÁS SELECCIONADAS',
                style: GoogleFonts.spaceGrotesk(fontSize: 10, color: Colors.white38,
                    letterSpacing: 1.5, fontWeight: FontWeight.w700)),
          ),
          ...topSel.take(5).map((item) => _IdeaStatRow(
            name: item['name'] ?? '',
            count: item['count'] ?? 0,
            max: (topSel.first['count'] as num?)?.toInt() ?? 1,
            color: const Color(0xFFE8FF47),
          )),
        ],
        if (topGen.isNotEmpty && topGen != topSel) ...[
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
            child: Text('🔄 IDEAS MÁS GENERADAS',
                style: GoogleFonts.spaceGrotesk(fontSize: 10, color: Colors.white38,
                    letterSpacing: 1.5, fontWeight: FontWeight.w700)),
          ),
          ...topGen.take(3).map((item) => _IdeaStatRow(
            name: item['name'] ?? '',
            count: item['count'] ?? 0,
            max: (topGen.first['count'] as num?)?.toInt() ?? 1,
            color: const Color(0xFF7C5CFC),
          )),
        ],
        if (typeSel.isNotEmpty) ...[
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
            child: Text('TIPOS PREFERIDOS',
                style: GoogleFonts.spaceGrotesk(fontSize: 10, color: Colors.white38,
                    letterSpacing: 1.5, fontWeight: FontWeight.w700)),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 14),
            child: Wrap(spacing: 8, runSpacing: 6,
              children: (typeSel.entries.toList()
                ..sort((a, b) => (b.value as int).compareTo(a.value as int)))
                .take(6)
                .map((e) => _TypeChip(label: e.key, count: e.value as int))
                .toList(),
            ),
          ),
        ] else
          const SizedBox(height: 14),
      ]),
    );
  }
}

class _StatPill extends StatelessWidget {
  final String label;
  final Color color;
  const _StatPill(this.label, this.color);
  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
    decoration: BoxDecoration(
      color: color.withOpacity(0.15),
      borderRadius: BorderRadius.circular(20),
      border: Border.all(color: color.withOpacity(0.4)),
    ),
    child: Text(label, style: TextStyle(color: color, fontSize: 10, fontWeight: FontWeight.w700)),
  );
}

class _IdeaStatRow extends StatelessWidget {
  final String name;
  final int count, max;
  final Color color;
  const _IdeaStatRow({required this.name, required this.count, required this.max, required this.color});
  @override
  Widget build(BuildContext context) {
    final frac = max > 0 ? count / max : 0.0;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 3, 16, 3),
      child: Row(children: [
        Expanded(flex: 3, child: Text(name, style: const TextStyle(
            color: Colors.white70, fontSize: 12), overflow: TextOverflow.ellipsis)),
        const SizedBox(width: 10),
        Expanded(flex: 2, child: ClipRRect(
          borderRadius: BorderRadius.circular(4),
          child: LinearProgressIndicator(
            value: frac.clamp(0, 1),
            backgroundColor: Colors.white10,
            valueColor: AlwaysStoppedAnimation<Color>(color),
            minHeight: 6,
          ),
        )),
        const SizedBox(width: 8),
        SizedBox(width: 24, child: Text('$count',
            style: TextStyle(color: color, fontSize: 11, fontWeight: FontWeight.w700),
            textAlign: TextAlign.right)),
      ]),
    );
  }
}

class _TypeChip extends StatelessWidget {
  final String label;
  final int count;
  const _TypeChip({required this.label, required this.count});
  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
    decoration: BoxDecoration(
      color: Colors.white.withOpacity(0.06),
      borderRadius: BorderRadius.circular(20),
      border: Border.all(color: Colors.white12),
    ),
    child: Text('$label  ×$count', style: const TextStyle(
        color: Colors.white54, fontSize: 11)),
  );
}

// ── Log sheet ─────────────────────────────────────────────────────────────────

void _showLogSheet(BuildContext context, String serviceId, String serviceName) {
  showModalBottomSheet(
    context: context,
    isScrollControlled: true,
    backgroundColor: Colors.transparent,
    builder: (_) => _LogSheet(serviceId: serviceId, serviceName: serviceName),
  );
}

class _LogSheet extends StatefulWidget {
  final String serviceId;
  final String serviceName;
  const _LogSheet({required this.serviceId, required this.serviceName});
  @override
  State<_LogSheet> createState() => _LogSheetState();
}

class _LogSheetState extends State<_LogSheet> {
  var    _lines   = <String>[];
  bool   _loading = true;
  bool   _showErr = false;
  final  _scroll  = ScrollController();
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _fetchLog();
    _timer = Timer.periodic(const Duration(seconds: 5), (_) {
      if (mounted && !_showErr) _fetchLog(silent: true);
    });
  }

  @override
  void dispose() { _timer?.cancel(); _scroll.dispose(); super.dispose(); }

  Future<void> _fetchLog({bool silent = false}) async {
    if (!silent) setState(() => _loading = true);
    final api = context.read<ApiService>();
    final raw = _showErr
        ? await api.getServiceErrorLog(widget.serviceId, lines: 80)
        : await api.getServiceLog(widget.serviceId, lines: 120);
    if (!mounted) return;
    setState(() { _lines = raw.split('\n'); _loading = false; });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) _scroll.animateTo(
          _scroll.position.maxScrollExtent,
          duration: const Duration(milliseconds: 300), curve: Curves.easeOut);
    });
  }

  @override
  Widget build(BuildContext context) {
    return DraggableScrollableSheet(
      initialChildSize: 0.85, minChildSize: 0.4, maxChildSize: 0.95,
      builder: (_, __) => Container(
        decoration: const BoxDecoration(
          color: Color(0xFF0F0F0F),
          borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
          border: Border(top: BorderSide(color: Color(0xFF2A2A2A))),
        ),
        child: Column(children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 16, 16, 8),
            child: Row(children: [
              Container(width: 4, height: 32,
                  decoration: BoxDecoration(color: const Color(0xFFE8FF47),
                      borderRadius: BorderRadius.circular(2))),
              const SizedBox(width: 12),
              Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(widget.serviceName, style: GoogleFonts.spaceGrotesk(
                    fontWeight: FontWeight.w700, fontSize: 16, color: Colors.white)),
                Text(_showErr ? 'Solo errores' : 'Log completo — auto-refresh 5s',
                    style: const TextStyle(color: Colors.white38, fontSize: 11)),
              ])),
              GestureDetector(
                onTap: () { setState(() => _showErr = !_showErr); _fetchLog(); },
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                  decoration: BoxDecoration(
                    color: _showErr ? const Color(0xFFFF4757).withOpacity(0.15) : Colors.white.withOpacity(0.05),
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: _showErr ? const Color(0xFFFF4757).withOpacity(0.4) : Colors.white12),
                  ),
                  child: Text(_showErr ? '⚠ Errores' : 'Completo',
                      style: TextStyle(color: _showErr ? const Color(0xFFFF4757) : Colors.white54,
                          fontSize: 11, fontWeight: FontWeight.w600)),
                ),
              ),
              const SizedBox(width: 8),
              GestureDetector(
                onTap: _fetchLog,
                child: Container(padding: const EdgeInsets.all(7),
                    decoration: BoxDecoration(color: Colors.white.withOpacity(0.05),
                        borderRadius: BorderRadius.circular(8)),
                    child: const Icon(Icons.refresh_rounded, size: 16, color: Colors.white54)),
              ),
              const SizedBox(width: 8),
              GestureDetector(
                onTap: () => Navigator.pop(context),
                child: const Icon(Icons.close_rounded, color: Colors.white38, size: 20),
              ),
            ]),
          ),
          const Divider(color: Color(0xFF2A2A2A), height: 1),
          Expanded(
            child: _loading && _lines.isEmpty
                ? const Center(child: CircularProgressIndicator(
                    valueColor: AlwaysStoppedAnimation(Color(0xFFE8FF47)), strokeWidth: 2))
                : ListView.builder(
                    controller: _scroll,
                    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                    itemCount: _lines.length,
                    itemBuilder: (_, i) {
                      final line = _lines[i];
                      Color color = Colors.white38;
                      if (line.contains(' OK   ') || line.contains('✓')) color = const Color(0xFF00FF87);
                      else if (line.contains(' ERROR') || line.contains('✗') || line.contains('CRIT')) color = const Color(0xFFFF4757);
                      else if (line.contains(' WARN ') || line.contains('⚠')) color = const Color(0xFFFFBF00);
                      else if (line.contains(' INFO ') || line.contains('→')) color = Colors.white60;
                      else if (line.contains('═') || line.contains('─') || line.contains('╔')) color = const Color(0xFFE8FF47).withOpacity(0.3);
                      return Padding(
                        padding: const EdgeInsets.symmetric(vertical: 1),
                        child: Text(line, style: TextStyle(fontFamily: 'monospace',
                            fontSize: 10.5, color: color, height: 1.4)),
                      );
                    }),
          ),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
            decoration: const BoxDecoration(border: Border(top: BorderSide(color: Color(0xFF1E1E1E)))),
            child: Row(children: [
              Container(width: 6, height: 6,
                  decoration: const BoxDecoration(color: Color(0xFF00FF87), shape: BoxShape.circle)),
              const SizedBox(width: 8),
              Text('${_lines.length} líneas  •  ${widget.serviceId}',
                  style: const TextStyle(color: Colors.white24, fontSize: 10)),
              const Spacer(),
              if (_loading) const SizedBox(width: 12, height: 12,
                  child: CircularProgressIndicator(strokeWidth: 1.5,
                      valueColor: AlwaysStoppedAnimation(Color(0xFFE8FF47)))),
            ]),
          ),
        ]),
      ),
    );
  }
}
