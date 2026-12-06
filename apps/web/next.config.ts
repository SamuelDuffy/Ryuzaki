import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // F9: the case workspace moved from /mock/workspace to /case (old links keep working).
  async redirects() {
    return [
      { source: "/mock/workspace", destination: "/case", permanent: true },
      { source: "/mock/workspace/report/:jobId", destination: "/report/:jobId", permanent: true },
    ];
  },
};

export default nextConfig;
