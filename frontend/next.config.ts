import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  /* config options here */
  cacheComponents: true,
  partialPrefetching: true,
  logging: {
    incomingRequests: {
      ignore: [/\/api\/auth\/google\/callback(?:\?|$)/],
    },
  },
};

export default nextConfig;
