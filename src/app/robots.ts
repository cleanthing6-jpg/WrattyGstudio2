import { MetadataRoute } from 'next';

export default function robots(): MetadataRoute.Robots {
  return {
    rules: {
      userAgent: '*',
      allow: '/',
      // Hide private pages and API routes from Google
      disallow: [
        '/api/',
        '/admin/',
        '/dashboard/',
        '/history/',
        '/sign-in/',
        '/sign-up/',
      ],
    },
    sitemap: 'https://wrattygstudio2.zevcloud.app/sitemap.xml',
  };
}
