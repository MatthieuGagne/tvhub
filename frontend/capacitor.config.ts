import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'ca.matthieugagne.tvhub',
  appName: 'tvhub',
  webDir: 'dist',
  android: { allowMixedContent: true },
  server: { androidScheme: 'https', cleartext: true },
  plugins: {
    CapacitorHttp: { enabled: true },
    SystemBars: { insetsHandling: 'native', initialViewportFitValueHint: 'cover' },
  },
};
export default config;
