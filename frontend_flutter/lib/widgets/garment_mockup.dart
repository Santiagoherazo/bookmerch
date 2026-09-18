import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:cached_network_image/cached_network_image.dart';

// ─────────────────────────────────────────────────────────────────────────────
//  GarmentMockup — widget de previsualización profesional
//
//  Recibe la URL de la imagen del diseño (fondo transparente, generada por Flux)
//  y la compone sobre un mockup SVG-path de la prenda con:
//    • sombras suaves de tela
//    • clip path en forma de camiseta / hoodie / tote
//    • blend mode "multiply" para que el diseño respete los pliegues
//    • selector de color de prenda en tiempo real
//
//  Uso:
//    GarmentMockup(
//      designImageUrl: 'http://backend:8000/api/designs/abc/image',
//      garment: GarmentShape.tshirt,
//      garmentColor: Color(0xFFE8E8E8),
//    )
// ─────────────────────────────────────────────────────────────────────────────

enum GarmentShape { tshirt, hoodie, longsleeve, totebag, cap, poster }

class GarmentMockup extends StatefulWidget {
  final String? designImageUrl;
  final GarmentShape garment;
  final Color garmentColor;
  final DesignPosition position;
  final double size;

  const GarmentMockup({
    super.key,
    this.designImageUrl,
    this.garment = GarmentShape.tshirt,
    this.garmentColor = const Color(0xFFE8E8E8),
    this.position = DesignPosition.center,
    this.size = 340,
  });

  @override
  State<GarmentMockup> createState() => _GarmentMockupState();
}

class _GarmentMockupState extends State<GarmentMockup>
    with SingleTickerProviderStateMixin {
  late AnimationController _fadeCtrl;
  late Animation<double> _fade;

  @override
  void initState() {
    super.initState();
    _fadeCtrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 600),
    );
    _fade = CurvedAnimation(parent: _fadeCtrl, curve: Curves.easeOut);
    _fadeCtrl.forward();
  }

  @override
  void didUpdateWidget(GarmentMockup old) {
    super.didUpdateWidget(old);
    if (old.garmentColor != widget.garmentColor ||
        old.garment != widget.garment) {
      _fadeCtrl.reset();
      _fadeCtrl.forward();
    }
  }

  @override
  void dispose() {
    _fadeCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return FadeTransition(
      opacity: _fade,
      child: SizedBox(
        width: widget.size,
        height: widget.size * 1.1,
        child: CustomPaint(
          painter: _GarmentBasePainter(
            shape: widget.garment,
            color: widget.garmentColor,
          ),
          child: _designOverlay(),
        ),
      ),
    );
  }

  Widget _designOverlay() {
    if (widget.designImageUrl == null) return const SizedBox.shrink();

    final rect = _designRect(widget.garment, widget.position, widget.size);

    return Positioned(
      left: rect.left,
      top: rect.top,
      width: rect.width,
      height: rect.height,
      child: ClipPath(
        clipper: _GarmentClipper(
          shape: widget.garment,
          canvasSize: widget.size,
        ),
        child: CachedNetworkImage(
          imageUrl: widget.designImageUrl!,
          httpHeaders: const {},
          fit: BoxFit.contain,
          color: widget.garmentColor.computeLuminance() < 0.4
              ? Colors.white.withOpacity(0.92)
              : null,
          colorBlendMode: widget.garmentColor.computeLuminance() < 0.4
              ? BlendMode.modulate
              : null,
          placeholder: (_, __) => const Center(
            child: SizedBox(
              width: 24,
              height: 24,
              child: CircularProgressIndicator(strokeWidth: 1.5),
            ),
          ),
          errorWidget: (_, __, ___) => const SizedBox.shrink(),
        ),
      ),
    );
  }

  Rect _designRect(GarmentShape shape, DesignPosition pos, double s) {
    // Coordenadas como fracción del tamaño del canvas
    switch (pos) {
      case DesignPosition.center:
        return Rect.fromLTWH(s * 0.28, s * 0.30, s * 0.44, s * 0.44);
      case DesignPosition.chestLeft:
        return Rect.fromLTWH(s * 0.18, s * 0.30, s * 0.26, s * 0.26);
      case DesignPosition.fullPrint:
        return Rect.fromLTWH(s * 0.10, s * 0.22, s * 0.80, s * 0.65);
    }
  }
}

// ── Posiciones de diseño en la prenda ──────────────────────────────────────
enum DesignPosition { center, chestLeft, fullPrint }

// ── Painter del cuerpo de la prenda ────────────────────────────────────────
class _GarmentBasePainter extends CustomPainter {
  final GarmentShape shape;
  final Color color;

  _GarmentBasePainter({required this.shape, required this.color});

  @override
  void paint(Canvas canvas, Size size) {
    final path = _buildPath(shape, size);
    final w = size.width;
    final h = size.height;

    // Sombra exterior
    final shadowPaint = Paint()
      ..color = Colors.black.withOpacity(0.12)
      ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 8);
    canvas.drawPath(path, shadowPaint);

    // Cuerpo principal
    canvas.drawPath(path, Paint()..color = color);

    // Pliegue del cuello / hombros
    final shoulderPath = _buildShoulderShade(shape, size);
    canvas.drawPath(
      shoulderPath,
      Paint()..color = Colors.black.withOpacity(0.06),
    );

    // Pliegue lateral izquierdo (sombra suave)
    final sideL = Path()
      ..moveTo(w * 0.10, h * 0.37)
      ..lineTo(w * 0.10, h * 0.95)
      ..lineTo(w * 0.14, h * 0.95)
      ..lineTo(w * 0.14, h * 0.37)
      ..close();
    canvas.drawPath(
      sideL,
      Paint()..color = Colors.black.withOpacity(0.04),
    );

    // Pliegue lateral derecho
    final sideR = Path()
      ..moveTo(w * 0.90, h * 0.37)
      ..lineTo(w * 0.90, h * 0.95)
      ..lineTo(w * 0.86, h * 0.95)
      ..lineTo(w * 0.86, h * 0.37)
      ..close();
    canvas.drawPath(
      sideR,
      Paint()..color = Colors.black.withOpacity(0.04),
    );

    // Pliegue horizontal en zona media (efecto tela colgando)
    final foldPaint = Paint()
      ..color = Colors.black.withOpacity(0.035)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.2;
    final fold1 = Path()
      ..moveTo(w * 0.26, h * 0.73)
      ..quadraticBezierTo(w * 0.29, h * 0.76, w * 0.32, h * 0.73);
    final fold2 = Path()
      ..moveTo(w * 0.62, h * 0.78)
      ..quadraticBezierTo(w * 0.65, h * 0.81, w * 0.68, h * 0.78);
    canvas.drawPath(fold1, foldPaint);
    canvas.drawPath(fold2, foldPaint);

    // Borde de la prenda
    final outlinePaint = Paint()
      ..color = color.computeLuminance() > 0.5
          ? Colors.black.withOpacity(0.10)
          : Colors.white.withOpacity(0.10)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 0.8;
    canvas.drawPath(path, outlinePaint);
  }

  Path _buildPath(GarmentShape shape, Size s) {
    final w = s.width;
    final h = s.height;

    switch (shape) {
      case GarmentShape.tshirt:
      case GarmentShape.longsleeve:
        // Camiseta clásica con cuello redondo
        return Path()
          ..moveTo(w * 0.30, h * 0.03)
          // Cuello izquierdo
          ..quadraticBezierTo(w * 0.38, h * 0.00, w * 0.50, h * 0.00)
          ..quadraticBezierTo(w * 0.62, h * 0.00, w * 0.70, h * 0.03)
          // Hombro derecho
          ..lineTo(w * 0.90, h * 0.10)
          // Manga derecha
          ..lineTo(w * 1.00, h * 0.27)
          ..lineTo(w * 0.88, h * 0.33)
          ..lineTo(w * 0.76, h * 0.14)
          // Cuerpo derecho
          ..lineTo(w * 0.90, h * 0.37)
          ..lineTo(w * 0.90, h * 0.95)
          // Base
          ..lineTo(w * 0.10, h * 0.95)
          // Cuerpo izquierdo
          ..lineTo(w * 0.10, h * 0.37)
          ..lineTo(w * 0.24, h * 0.14)
          // Manga izquierda
          ..lineTo(w * 0.12, h * 0.33)
          ..lineTo(w * 0.00, h * 0.27)
          ..lineTo(w * 0.10, h * 0.10)
          ..close();

      case GarmentShape.hoodie:
        // Hoodie con capucha
        return Path()
          ..moveTo(w * 0.28, h * 0.03)
          // Capucha
          ..quadraticBezierTo(w * 0.30, h * -0.02, w * 0.50, h * -0.02)
          ..quadraticBezierTo(w * 0.70, h * -0.02, w * 0.72, h * 0.03)
          // Hombro derecho
          ..lineTo(w * 0.90, h * 0.11)
          // Manga derecha
          ..lineTo(w * 1.00, h * 0.28)
          ..lineTo(w * 0.88, h * 0.34)
          ..lineTo(w * 0.78, h * 0.16)
          // Cuerpo derecho
          ..lineTo(w * 0.90, h * 0.38)
          ..lineTo(w * 0.90, h * 0.95)
          // Bolsillo central (efecto visual)
          ..lineTo(w * 0.10, h * 0.95)
          ..lineTo(w * 0.10, h * 0.38)
          ..lineTo(w * 0.22, h * 0.16)
          ..lineTo(w * 0.12, h * 0.34)
          ..lineTo(w * 0.00, h * 0.28)
          ..lineTo(w * 0.10, h * 0.11)
          ..close();

      case GarmentShape.totebag:
        // Tote bag
        final bag = Path()
          // Asa izquierda
          ..moveTo(w * 0.28, h * 0.05)
          ..quadraticBezierTo(w * 0.20, h * 0.05, w * 0.18, h * 0.18)
          ..quadraticBezierTo(w * 0.16, h * 0.30, w * 0.24, h * 0.30)
          ..lineTo(w * 0.26, h * 0.30)
          ..quadraticBezierTo(w * 0.20, h * 0.30, w * 0.22, h * 0.18)
          ..quadraticBezierTo(w * 0.24, h * 0.12, w * 0.30, h * 0.12)
          // cuerpo top-left
          ..lineTo(w * 0.10, h * 0.30)
          ..lineTo(w * 0.10, h * 0.95)
          ..lineTo(w * 0.90, h * 0.95)
          ..lineTo(w * 0.90, h * 0.30)
          // Asa derecha (top-right)
          ..lineTo(w * 0.70, h * 0.12)
          ..quadraticBezierTo(w * 0.76, h * 0.12, w * 0.78, h * 0.18)
          ..quadraticBezierTo(w * 0.80, h * 0.30, w * 0.74, h * 0.30)
          ..lineTo(w * 0.76, h * 0.30)
          ..lineTo(w * 0.82, h * 0.30)
          ..quadraticBezierTo(w * 0.84, h * 0.30, w * 0.82, h * 0.18)
          ..quadraticBezierTo(w * 0.80, h * 0.05, w * 0.72, h * 0.05)
          ..close();
        return bag;
    }
  }

  Path _buildShoulderShade(GarmentShape shape, Size s) {
    final w = s.width;
    final h = s.height;
    if (shape == GarmentShape.totebag) return Path();
    return Path()
      ..moveTo(w * 0.30, h * 0.03)
      ..quadraticBezierTo(w * 0.50, h * 0.00, w * 0.70, h * 0.03)
      ..lineTo(w * 0.76, h * 0.14)
      ..lineTo(w * 0.90, h * 0.37)
      ..lineTo(w * 0.88, h * 0.40)
      ..lineTo(w * 0.74, h * 0.18)
      ..lineTo(w * 0.68, h * 0.06)
      ..quadraticBezierTo(w * 0.50, h * 0.03, w * 0.32, h * 0.06)
      ..lineTo(w * 0.26, h * 0.18)
      ..lineTo(w * 0.12, h * 0.40)
      ..lineTo(w * 0.10, h * 0.37)
      ..lineTo(w * 0.24, h * 0.14)
      ..close();
  }

  @override
  bool shouldRepaint(_GarmentBasePainter old) =>
      old.color != color || old.shape != shape;
}

// ── ClipPath en forma de prenda para la imagen del diseño ─────────────────
class _GarmentClipper extends CustomClipper<Path> {
  final GarmentShape shape;
  final double canvasSize;

  _GarmentClipper({required this.shape, required this.canvasSize});

  @override
  Path getClip(Size size) {
    // Reutiliza el mismo path del painter pero escalado a este widget
    return _GarmentBasePainter(shape: shape, color: Colors.black)
        ._buildPath(shape, Size(canvasSize, canvasSize * 1.1));
  }

  @override
  bool shouldReclip(_GarmentClipper old) =>
      old.shape != shape || old.canvasSize != canvasSize;
}


// ─────────────────────────────────────────────────────────────────────────────
//  GarmentMockupCard — card completa con mockup + selector de color + info
// ─────────────────────────────────────────────────────────────────────────────

class GarmentMockupCard extends StatefulWidget {
  final Map<String, dynamic> design;
  final String imageUrl;
  final VoidCallback? onShare;
  final VoidCallback? onDownload;

  const GarmentMockupCard({
    super.key,
    required this.design,
    required this.imageUrl,
    this.onShare,
    this.onDownload,
  });

  @override
  State<GarmentMockupCard> createState() => _GarmentMockupCardState();
}

class _GarmentMockupCardState extends State<GarmentMockupCard> {
  Color _garmentColor = const Color(0xFFE8E8E8);
  DesignPosition _position = DesignPosition.center;

  static const _colors = [
    (Color(0xFFE8E8E8), 'Blanco'),
    (Color(0xFF2C2C2C), 'Negro'),
    (Color(0xFF4A5568), 'Gris'),
    (Color(0xFFC53030), 'Rojo'),
    (Color(0xFF2B6CB0), 'Azul'),
    (Color(0xFF276749), 'Verde'),
    (Color(0xFFD69E2E), 'Mostaza'),
    (Color(0xFF553C9A), 'Morado'),
  ];

  GarmentShape _shapeFromString(String? g) {
    switch (g) {
      case 'hoodie':     return GarmentShape.hoodie;
      case 'longsleeve': return GarmentShape.longsleeve;
      case 'totebag':    return GarmentShape.totebag;
      default:           return GarmentShape.tshirt;
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final garment = _shapeFromString(widget.design['garment']);
    final ideaName = widget.design['idea']?['nombre'] ?? 'Diseño';
    final style = widget.design['style'] ?? '';
    final garmentLabel = widget.design['garment'] ?? 'tshirt';

    return Container(
      decoration: BoxDecoration(
        color: theme.colorScheme.surface,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: Colors.white10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // ── Zona del mockup ──
          Container(
            height: 320,
            decoration: BoxDecoration(
              color: _mockupBg(_garmentColor),
              borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
            ),
            child: Center(
              child: GarmentMockup(
                designImageUrl: widget.imageUrl,
                garment: garment,
                garmentColor: _garmentColor,
                position: _position,
                size: 260,
              ),
            ),
          ),

          Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                // Nombre e info
                Row(children: [
                  Expanded(
                    child: Text(
                      ideaName,
                      style: theme.textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  _pill('$garmentLabel · $style'),
                ]),
                const SizedBox(height: 16),

                // Selector de color
                Text(
                  'COLOR DE PRENDA',
                  style: TextStyle(
                    fontSize: 10,
                    fontWeight: FontWeight.w700,
                    color: Colors.white38,
                    letterSpacing: 1.5,
                  ),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  children: _colors.map((c) {
                    final isSelected = c.$1 == _garmentColor;
                    return GestureDetector(
                      onTap: () => setState(() => _garmentColor = c.$1),
                      child: Tooltip(
                        message: c.$2,
                        child: AnimatedContainer(
                          duration: const Duration(milliseconds: 200),
                          width: 26,
                          height: 26,
                          decoration: BoxDecoration(
                            color: c.$1,
                            shape: BoxShape.circle,
                            border: Border.all(
                              color: isSelected
                                  ? Colors.white
                                  : Colors.white.withOpacity(0.15),
                              width: isSelected ? 2.5 : 1,
                            ),
                            boxShadow: isSelected
                                ? [BoxShadow(
                                    color: Colors.white.withOpacity(0.25),
                                    blurRadius: 6,
                                  )]
                                : null,
                          ),
                        ),
                      ),
                    );
                  }).toList(),
                ),
                const SizedBox(height: 16),

                // Selector de posición
                Text(
                  'POSICIÓN',
                  style: TextStyle(
                    fontSize: 10,
                    fontWeight: FontWeight.w700,
                    color: Colors.white38,
                    letterSpacing: 1.5,
                  ),
                ),
                const SizedBox(height: 8),
                Row(
                  children: [
                    _posBtn('Centro', DesignPosition.center),
                    const SizedBox(width: 8),
                    _posBtn('Pecho izq.', DesignPosition.chestLeft),
                    const SizedBox(width: 8),
                    _posBtn('Full', DesignPosition.fullPrint),
                  ],
                ),
                const SizedBox(height: 16),

                // Acciones
                Row(children: [
                  if (widget.onShare != null) ...[
                    Expanded(
                      child: _ActionBtn(
                        icon: Icons.ios_share_rounded,
                        label: 'Compartir',
                        onTap: widget.onShare!,
                      ),
                    ),
                    const SizedBox(width: 8),
                  ],
                  if (widget.onDownload != null)
                    Expanded(
                      child: _ActionBtn(
                        icon: Icons.download_rounded,
                        label: 'Descargar',
                        onTap: widget.onDownload!,
                        accent: true,
                      ),
                    ),
                ]),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _posBtn(String label, DesignPosition pos) {
    final active = _position == pos;
    return Expanded(
      child: GestureDetector(
        onTap: () => setState(() => _position = pos),
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 200),
          padding: const EdgeInsets.symmetric(vertical: 7),
          decoration: BoxDecoration(
            color: active
                ? const Color(0xFFE8FF47).withOpacity(0.15)
                : Colors.white.withOpacity(0.05),
            borderRadius: BorderRadius.circular(8),
            border: Border.all(
              color: active
                  ? const Color(0xFFE8FF47).withOpacity(0.5)
                  : Colors.white12,
            ),
          ),
          child: Text(
            label,
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: 11,
              fontWeight: FontWeight.w600,
              color: active ? const Color(0xFFE8FF47) : Colors.white54,
            ),
          ),
        ),
      ),
    );
  }

  Widget _pill(String text) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
    decoration: BoxDecoration(
      color: Colors.white.withOpacity(0.08),
      borderRadius: BorderRadius.circular(6),
    ),
    child: Text(
      text,
      style: const TextStyle(
        fontSize: 10,
        color: Colors.white54,
        fontWeight: FontWeight.w500,
      ),
    ),
  );

  Color _mockupBg(Color garmentColor) {
    // Fondo que contraste bien con el color de prenda
    final lum = garmentColor.computeLuminance();
    if (lum > 0.7) return const Color(0xFF1A1A1A);
    if (lum < 0.08) return const Color(0xFF2A2A2A);
    return const Color(0xFF111111);
  }
}

class _ActionBtn extends StatelessWidget {
  final IconData icon;
  final String label;
  final VoidCallback onTap;
  final bool accent;

  const _ActionBtn({
    required this.icon,
    required this.label,
    required this.onTap,
    this.accent = false,
  });

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 11),
        decoration: BoxDecoration(
          color: accent
              ? const Color(0xFFE8FF47)
              : Colors.white.withOpacity(0.07),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Row(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(
              icon,
              size: 16,
              color: accent ? Colors.black : Colors.white70,
            ),
            const SizedBox(width: 6),
            Text(
              label,
              style: TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w600,
                color: accent ? Colors.black : Colors.white70,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
