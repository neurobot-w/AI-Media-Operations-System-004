import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Vercel builds its own optimized function output; standalone is for Docker/Railway.
  output: process.env.VERCEL ? undefined : "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  allowedDevOrigins: ["*.e2b.app", "localhost", "127.0.0.1"],
};

export default nextConfig;
