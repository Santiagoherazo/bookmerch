import 'dart:async';
import 'package:flutter/material.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:provider/provider.dart';
import '../services/api_service.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});
  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen>
    with SingleTickerProviderStateMixin {

  int   _servicesOnline = 0;
  final _servicesTotal  = 5;
  bool  _statusChecked  = false;
  Timer? _statusTimer;

  // GPU snapshot liviano para el home (solo modelo + cola)
  String? _gpuModel;
  bool    _gpuBusy  = false;
  int     _gpuQueue = 0;

  // Idea stats rápidas
  int _totalGenerated = 0;
  int _totalSelected  = 0;

  late AnimationController _pulse;

  @override
  void initState() {
    super.initState();
    _pulse = AnimationController(
        vsync: this, duration: const Duration(milliseconds: 1500))
      ..repeat(reverse: true);
    _quickCheck();
    _loadGpuMini();
    _loadIdeaMini();
    _statusTimer = Timer.periodic(const Duration(seconds: 45), (_) {
      _quickCheck();
      _loadGpuMini();
    });
  }

  @override
  void dispose() {
    _pulse.dispose();
    _statusTimer?.cancel();
    super.dispose();
  }

  Future<void> _quickCheck() async {
    if (!mounted) return;
    final api = context.read<ApiService>();
    int online = 0;
    try { final h = await api.healthDeep();
      if (h['status'] == 'ok') online++;
      if (h['redis'] == true) online++;
    } catch (_) {}
    try { final o = await api.ollamaStatus(); if (o['running'] == true) online++; } catch (_) {}
    try { final c = await api.comfyuiStatus(); if (c['running'] == true) online++; } catch (_) {}
    try { final w = await api.workerStatus(); if (w['running'] == true) online++; } catch (_) {}
    if (mounted) setState(() { _servicesOnline = online; _statusChecked = true; });
  }

  Future<void> _loadGpuMini() async {
    if (!mounted) return;
    final api  = context.read<ApiService>();
    final data = await api.gpuStatus();
    if (!mounted) return;
    final ol = (data['ollama'] as Map?) ?? {};
    final cy = (data['comfyui'] as Map?) ?? {};
    setState(() {
      _gpuModel = ol['loaded_model'] as String?;
      _gpuBusy  = (cy['queue_running'] as int? ?? 0) > 0;
      _gpuQueue = (cy['queue_pending'] as int? ?? 0);
    });
  }

  Future<void> _loadIdeaMini() async {
    if (!mounted) return;
    final api   = context.read<ApiService>();
    final stats = await api.ideaStats();
    if (!mounted) return;
    setState(() {
      _totalGenerated = stats['total_generated'] as int? ?? 0;
      _totalSelected  = stats['total_selected']  as int? ?? 0;
    });
  }

  @override
  Widget build(BuildContext context) {
    final accent = Theme.of(context).colorScheme.primary;

    return Scaffold(
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(24, 24, 24, 8),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [

              // ── Header ─────────────────────────────────────────────────
              Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
                Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('BOOK', style: GoogleFonts.spaceGrotesk(
                      fontSize: 40, fontWeight: FontWeight.w900, color: accent, height: 1)),
                  Text('MERCH', style: GoogleFonts.spaceGrotesk(
                      fontSize: 40, fontWeight: FontWeight.w900, color: Colors.white, height: 1)),
                ]),
                Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
                  Row(mainAxisSize: MainAxisSize.min, children: [
                    const Text('v16', style: TextStyle(color: Colors.white30, fontSize: 12)),
                  ]),
                  const SizedBox(height: 4),
                  // GPU badge compacto
                  if (_gpuModel != null || _gpuBusy)
                    _MiniGpuBadge(model: _gpuModel, busy: _gpuBusy, queue: _gpuQueue),
                ]),
              ]),
              const SizedBox(height: 6),
              const Text('AI-powered merch design studio',
                  style: TextStyle(color: Colors.white54, fontSize: 14)),
              const SizedBox(height: 18),

              // ── Banner servicios ────────────────────────────────────────
              _ServiceStatusBanner(
                online: _servicesOnline,
                total:  _servicesTotal,
                checked: _statusChecked,
                pulse:  _pulse,
                onTap:  () => Navigator.pushNamed(context, '/services').then((_) => _quickCheck()),
              ),
              const SizedBox(height: 20),

              // ── Stats rápidas (ideas) ───────────────────────────────────
              if (_totalGenerated > 0)
                _QuickStats(generated: _totalGenerated, selected: _totalSelected),

              const SizedBox(height: 20),

              // ── Quick actions ───────────────────────────────────────────
              GridView.count(
                crossAxisCount: 2,
                shrinkWrap: true,
                physics: const NeverScrollableScrollPhysics(),
                crossAxisSpacing: 14,
                mainAxisSpacing: 14,
                childAspectRatio: 1.25,
                children: [
                  _ActionCard(
                    icon: '📚', title: 'Design Studio',
                    subtitle: 'Sube un libro, genera diseños',
                    color: accent,
                    onTap: () => Navigator.pushNamed(context, '/studio'),
                  ),
                  _ActionCard(
                    icon: '🔥', title: 'Skills & Trends',
                    subtitle: 'Diseños en tendencia',
                    color: const Color(0xFFFF4757),
                    onTap: () => Navigator.pushNamed(context, '/skills'),
                  ),
                  _ActionCard(
                    icon: '🖼️', title: 'Galería',
                    subtitle: 'Ver diseños generados',
                    color: const Color(0xFF7C5CFC),
                    onTap: () => Navigator.pushNamed(context, '/gallery'),
                  ),
                  _ActionCard(
                    icon: '📡', title: 'Servicios',
                    subtitle: 'Monitor + GPU en tiempo real',
                    color: const Color(0xFF00FF87),
                    badge: _servicesOnline < _servicesTotal ? '!' : null,
                    onTap: () => Navigator.pushNamed(context, '/services'),
                  ),
                ],
              ),
              const SizedBox(height: 28),

              // ── Tendencias ──────────────────────────────────────────────
              Text('🔥 TENDENCIAS', style: GoogleFonts.spaceGrotesk(
                  fontSize: 11, fontWeight: FontWeight.w700,
                  color: Colors.white38, letterSpacing: 2)),
              const SizedBox(height: 12),
              SizedBox(
                height: 72,
                child: ListView(
                  scrollDirection: Axis.horizontal,
                  children: const [
                    _TrendChip('Y2K Revival',    '9/10', Color(0xFFFF69B4)),
                    _TrendChip('Coquette',       '8/10', Color(0xFFFFB3C6)),
                    _TrendChip('Gorpcore',       '8/10', Color(0xFF8BC34A)),
                    _TrendChip('Dark Academia',  '8/10', Color(0xFF795548)),
                    _TrendChip('Maximalism',     '7/10', Color(0xFFFF9800)),
                    _TrendChip('Hyperpop',       '7/10', Color(0xFF7C5CFC)),
                    _TrendChip('Cottagecore',    '7/10', Color(0xFF4CAF50)),
                    _TrendChip('Indie Sleaze',   '6/10', Color(0xFF00BCD4)),
                  ],
                ),
              ),
              const SizedBox(height: 20),
            ],
          ),
        ),
      ),
      bottomNavigationBar: const _BottomNav(currentIndex: 0),
    );
  }
}

// ── Mini GPU badge (header) ───────────────────────────────────────────────────

class _MiniGpuBadge extends StatelessWidget {
  final String? model;
  final bool busy;
  final int queue;
  const _MiniGpuBadge({this.model, required this.busy, required this.queue});

  @override
  Widget build(BuildContext context) {
    final color = busy ? const Color(0xFFFF4757) : const Color(0xFF00FF87);
    final label = busy
        ? '⚡ Generando'
        : model != null
            ? '🧠 ${model!.split(':').first}'
            : '🖥️ GPU idle';
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      decoration: BoxDecoration(
        color: color.withOpacity(0.12),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: color.withOpacity(0.35)),
      ),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Container(width: 5, height: 5,
            decoration: BoxDecoration(shape: BoxShape.circle, color: color)),
        const SizedBox(width: 5),
        Text(label, style: TextStyle(color: color, fontSize: 10, fontWeight: FontWeight.w700)),
        if (queue > 0) ...[
          const SizedBox(width: 5),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 1),
            decoration: BoxDecoration(
              color: const Color(0xFFFFBF00).withOpacity(0.2),
              borderRadius: BorderRadius.circular(4),
            ),
            child: Text('+$queue',
                style: const TextStyle(color: Color(0xFFFFBF00),
                    fontSize: 9, fontWeight: FontWeight.w800)),
          ),
        ],
      ]),
    );
  }
}

// ── Quick stats ───────────────────────────────────────────────────────────────

class _QuickStats extends StatelessWidget {
  final int generated, selected;
  const _QuickStats({required this.generated, required this.selected});

  @override
  Widget build(BuildContext context) {
    return Row(children: [
      _StatBox(label: 'Ideas generadas', value: '$generated', color: const Color(0xFF7C5CFC)),
      const SizedBox(width: 10),
      _StatBox(label: 'Seleccionadas',   value: '$selected',  color: const Color(0xFFE8FF47)),
      const SizedBox(width: 10),
      _StatBox(
        label: 'Tasa selección',
        value: generated > 0
            ? '${(selected / generated * 100).toStringAsFixed(0)}%'
            : '—',
        color: const Color(0xFF00D2FF),
      ),
    ]);
  }
}

class _StatBox extends StatelessWidget {
  final String label, value;
  final Color color;
  const _StatBox({required this.label, required this.value, required this.color});

  @override
  Widget build(BuildContext context) => Expanded(
    child: Container(
      padding: const EdgeInsets.symmetric(vertical: 12, horizontal: 10),
      decoration: BoxDecoration(
        color: color.withOpacity(0.08),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: color.withOpacity(0.2)),
      ),
      child: Column(children: [
        Text(value, style: GoogleFonts.spaceGrotesk(
            fontSize: 20, fontWeight: FontWeight.w800, color: color)),
        const SizedBox(height: 2),
        Text(label, style: const TextStyle(color: Colors.white38, fontSize: 10),
            textAlign: TextAlign.center),
      ]),
    ),
  );
}

// ── Service banner ────────────────────────────────────────────────────────────

class _ServiceStatusBanner extends StatelessWidget {
  final int online, total;
  final bool checked;
  final AnimationController pulse;
  final VoidCallback onTap;
  const _ServiceStatusBanner({required this.online, required this.total,
      required this.checked, required this.pulse, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final allOk = online == total && checked;
    final color = !checked
        ? Colors.white24
        : allOk
            ? const Color(0xFF00FF87)
            : online == 0
                ? const Color(0xFFFF4757)
                : const Color(0xFFFFBF00);

    final label = !checked
        ? 'Verificando servicios…'
        : allOk
            ? 'Todos los servicios operativos'
            : '$online/$total servicios activos';

    return GestureDetector(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        decoration: BoxDecoration(
          color: color.withOpacity(0.08),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: color.withOpacity(0.3)),
        ),
        child: Row(children: [
          AnimatedBuilder(
            animation: pulse,
            builder: (_, __) => Container(
              width: 8, height: 8,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: color.withOpacity(0.4 + pulse.value * 0.6),
                boxShadow: [BoxShadow(color: color.withOpacity(0.5), blurRadius: 5)],
              ),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(child: Text(label, style: GoogleFonts.spaceGrotesk(
              fontSize: 13, fontWeight: FontWeight.w600, color: color))),
          if (checked) ...[
            ...List.generate(total, (i) => Container(
              width: 6, height: 6,
              margin: const EdgeInsets.only(left: 4),
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: i < online ? color : Colors.white12,
              ),
            )),
            const SizedBox(width: 8),
          ],
          Icon(Icons.chevron_right_rounded, color: color.withOpacity(0.6), size: 18),
        ]),
      ),
    );
  }
}

// ── Action card ───────────────────────────────────────────────────────────────

class _ActionCard extends StatelessWidget {
  final String icon, title, subtitle;
  final String? badge;
  final Color color;
  final VoidCallback onTap;
  const _ActionCard({required this.icon, required this.title, required this.subtitle,
      required this.color, required this.onTap, this.badge});

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Stack(children: [
        Container(
          width: double.infinity,
          decoration: BoxDecoration(
            color: color.withOpacity(0.1),
            borderRadius: BorderRadius.circular(20),
            border: Border.all(color: color.withOpacity(0.3)),
          ),
          padding: const EdgeInsets.all(18),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
            Text(icon, style: const TextStyle(fontSize: 26)),
            Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(title, style: GoogleFonts.spaceGrotesk(
                  fontWeight: FontWeight.w700, fontSize: 14, color: Colors.white)),
              const SizedBox(height: 2),
              Text(subtitle, style: const TextStyle(color: Colors.white54, fontSize: 11)),
            ]),
          ]),
        ),
        if (badge != null)
          Positioned(
            right: 10, top: 10,
            child: Container(
              width: 18, height: 18,
              decoration: const BoxDecoration(
                  color: Color(0xFFFF4757), shape: BoxShape.circle),
              child: Center(child: Text(badge!, style: const TextStyle(
                  color: Colors.white, fontSize: 11, fontWeight: FontWeight.w800))),
            ),
          ),
      ]),
    );
  }
}

// ── Trend chip ────────────────────────────────────────────────────────────────

class _TrendChip extends StatelessWidget {
  final String label, score;
  final Color color;
  const _TrendChip(this.label, this.score, this.color);

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(right: 10),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
        color: color.withOpacity(0.13),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: color.withOpacity(0.35)),
      ),
      child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
        Text(label, style: GoogleFonts.spaceGrotesk(
            fontWeight: FontWeight.w600, fontSize: 12, color: Colors.white)),
        const SizedBox(height: 2),
        Text('Score: $score', style: TextStyle(
            color: color, fontSize: 10, fontWeight: FontWeight.w700)),
      ]),
    );
  }
}

// ── Bottom nav ────────────────────────────────────────────────────────────────

class _BottomNav extends StatelessWidget {
  final int currentIndex;
  const _BottomNav({required this.currentIndex});

  @override
  Widget build(BuildContext context) {
    return BottomNavigationBar(
      currentIndex: currentIndex,
      backgroundColor: const Color(0xFF1A1A1A),
      selectedItemColor: Theme.of(context).colorScheme.primary,
      unselectedItemColor: Colors.white38,
      type: BottomNavigationBarType.fixed,
      selectedLabelStyle: GoogleFonts.spaceGrotesk(fontSize: 11, fontWeight: FontWeight.w600),
      unselectedLabelStyle: GoogleFonts.spaceGrotesk(fontSize: 11),
      onTap: (i) {
        const routes = ['/', '/studio', '/skills', '/gallery'];
        if (i < routes.length) Navigator.pushNamed(context, routes[i]);
      },
      items: const [
        BottomNavigationBarItem(icon: Icon(Icons.home_outlined), label: 'Inicio'),
        BottomNavigationBarItem(icon: Icon(Icons.auto_fix_high), label: 'Studio'),
        BottomNavigationBarItem(icon: Icon(Icons.trending_up),   label: 'Skills'),
        BottomNavigationBarItem(icon: Icon(Icons.grid_view),     label: 'Galería'),
      ],
    );
  }
}
