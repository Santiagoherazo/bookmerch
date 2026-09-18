import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:google_fonts/google_fonts.dart';
import 'services/api_service.dart';
import 'services/session_service.dart';
import 'screens/home_screen.dart';
import 'screens/design_studio_screen.dart';
import 'screens/skills_screen.dart';
import 'screens/gallery_screen.dart';
import 'screens/generate_screen.dart';
import 'screens/idea_history_screen.dart';
import 'screens/services_screen.dart';

void main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final session = StudioSession();
  await session.loadFromDisk(); // Restaurar sesión persistida
  runApp(BookMerchApp(session: session));
}

class BookMerchApp extends StatelessWidget {
  final StudioSession session;
  const BookMerchApp({super.key, required this.session});

  @override
  Widget build(BuildContext context) {
    return MultiProvider(
      providers: [
        Provider<ApiService>(create: (_) => ApiService()),
        ChangeNotifierProvider<StudioSession>.value(value: session),
      ],
      child: MaterialApp(
        title: 'BookMerch Studio',
        debugShowCheckedModeBanner: false,
        theme: _buildTheme(),
        home: const HomeScreen(),
        routes: {
          '/':            (ctx) => const HomeScreen(),
          '/studio':      (ctx) => const DesignStudioScreen(),
          '/skills':      (ctx) => const SkillsScreen(),
          '/gallery':     (ctx) => const GalleryScreen(),
          '/generate':    (ctx) => const GenerateScreen(),
          '/idea-history':(ctx) => const IdeaHistoryScreen(),
          '/services':    (ctx) => const ServicesScreen(),
        },
      ),
    );
  }

  ThemeData _buildTheme() {
    const bg      = Color(0xFF0D0D0D);
    const surface = Color(0xFF1A1A1A);
    const accent  = Color(0xFFE8FF47);
    const accent2 = Color(0xFFFF4757);

    return ThemeData(
      useMaterial3: true,
      brightness: Brightness.dark,
      scaffoldBackgroundColor: bg,
      colorScheme: ColorScheme.dark(
        // FIX v38-BAJO: ColorScheme.background deprecado en Flutter 3.22+, usar surface
        surface: bg,
        primary: accent,
        secondary: accent2,
        onPrimary: Colors.black,
        onSurface: Colors.white,
      ),
      textTheme: GoogleFonts.spaceGroteskTextTheme(
        ThemeData.dark().textTheme,
      ).copyWith(
        displayLarge: GoogleFonts.spaceGrotesk(
          fontSize: 48, fontWeight: FontWeight.w800, color: Colors.white,
        ),
        headlineMedium: GoogleFonts.spaceGrotesk(
          fontSize: 24, fontWeight: FontWeight.w700, color: Colors.white,
        ),
      ),
      cardTheme: const CardTheme(
        color: surface,
        elevation: 0,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.all(Radius.circular(16))),
      ),
      elevatedButtonTheme: ElevatedButtonThemeData(
        style: ElevatedButton.styleFrom(
          backgroundColor: accent,
          foregroundColor: Colors.black,
          padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 14),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          textStyle: GoogleFonts.spaceGrotesk(
            fontWeight: FontWeight.w700, fontSize: 15,
          ),
        ),
      ),
      appBarTheme: AppBarTheme(
        backgroundColor: bg,
        elevation: 0,
        titleTextStyle: GoogleFonts.spaceGrotesk(
          fontSize: 20, fontWeight: FontWeight.w700, color: Colors.white,
        ),
      ),
    );
  }
}
