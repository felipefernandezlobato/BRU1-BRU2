import type { NextConfig } from "next";

// Desde el 2026-12-19 esta app vive dentro de BRU: https://bru-basel.vercel.app/tiendas
// Toda ruta vieja salta a la misma ruta en BRU, asi que marcadores y enlaces
// siguen funcionando. Temporal (307), no permanente: si hubiera que volver,
// basta con borrar esto y desplegar, sin caches de navegador que lo impidan.
// Los datos no se mueven: BRU escribe en la misma base que esta app.
const BRU = "https://bru-basel.vercel.app/tiendas";

const nextConfig: NextConfig = {
  async redirects() {
    return [
      { source: "/", destination: BRU, permanent: false },
      { source: "/:path*", destination: `${BRU}/:path*`, permanent: false },
    ];
  },
};

export default nextConfig;
