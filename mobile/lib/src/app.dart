import 'package:flutter/material.dart';

import 'auth/auth_api.dart';
import 'data/mobile_api.dart';
import 'platform/secure_local_store.dart';
import 'presentation/auth_flow.dart';
import 'presentation/ui.dart';

class DoseHearthApp extends StatelessWidget {
  const DoseHearthApp({
    super.key,
    this.secureStore,
    this.apiFactory,
    this.dataApiFactory,
  });

  final SecureKeyValueStore? secureStore;
  final DoseHearthAuthApiFactory? apiFactory;
  final DoseHearthDataApiFactory? dataApiFactory;

  @override
  Widget build(BuildContext context) {
    final ColorScheme scheme = ColorScheme.fromSeed(
      seedColor: AppPalette.violet,
      brightness: Brightness.light,
    ).copyWith(
      primary: AppPalette.violet,
      secondary: AppPalette.orange,
      surface: Colors.white,
      error: AppPalette.orange,
    );

    return MaterialApp(
      title: 'DoseHearth',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: scheme,
        useMaterial3: true,
        scaffoldBackgroundColor: AppPalette.canvas,
        fontFamilyFallback: const <String>['Roboto', 'sans-serif'],
        appBarTheme: const AppBarTheme(
          backgroundColor: Colors.white,
          foregroundColor: AppPalette.ink,
          surfaceTintColor: Colors.transparent,
          elevation: 0,
        ),
        navigationBarTheme: NavigationBarThemeData(
          backgroundColor: Colors.white,
          indicatorColor: AppPalette.violetSoft,
          labelTextStyle: WidgetStateProperty.resolveWith<TextStyle?>(
            (Set<WidgetState> states) => TextStyle(
              color: states.contains(WidgetState.selected)
                  ? AppPalette.violetDark
                  : AppPalette.muted,
              fontSize: 11,
              fontWeight: states.contains(WidgetState.selected)
                  ? FontWeight.w800
                  : FontWeight.w600,
            ),
          ),
        ),
        filledButtonTheme: FilledButtonThemeData(
          style: FilledButton.styleFrom(
            backgroundColor: AppPalette.violet,
            foregroundColor: Colors.white,
            minimumSize: const Size(0, 52),
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(16),
            ),
            textStyle: const TextStyle(fontWeight: FontWeight.w800),
          ),
        ),
        outlinedButtonTheme: OutlinedButtonThemeData(
          style: OutlinedButton.styleFrom(
            foregroundColor: AppPalette.violetDark,
            side: const BorderSide(color: Color(0xFFCFC5F8)),
            minimumSize: const Size(0, 50),
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(16),
            ),
            textStyle: const TextStyle(fontWeight: FontWeight.w700),
          ),
        ),
        inputDecorationTheme: InputDecorationTheme(
          filled: true,
          fillColor: Colors.white,
          contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 16),
          border: OutlineInputBorder(
            borderRadius: BorderRadius.circular(16),
            borderSide: const BorderSide(color: AppPalette.border),
          ),
          enabledBorder: OutlineInputBorder(
            borderRadius: BorderRadius.circular(16),
            borderSide: const BorderSide(color: AppPalette.border),
          ),
          focusedBorder: OutlineInputBorder(
            borderRadius: BorderRadius.circular(16),
            borderSide: const BorderSide(color: AppPalette.violet, width: 1.5),
          ),
        ),
      ),
      home: AuthGate(
        secureStore: secureStore,
        apiFactory: apiFactory,
        dataApiFactory: dataApiFactory,
      ),
    );
  }
}
