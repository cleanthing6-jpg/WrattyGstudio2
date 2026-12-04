import { clerkMiddleware, createRouteMatcher } from "@clerk/nextjs/server";

const isPublicRoute = createRouteMatcher([
  '/', 
  '/studio(.*)', 
  '/developers(.*)', 
  '/why-adaptive(.*)',
  '/pricing(.*)',
  '/sign-in(.*)',
  '/sign-up(.*)',
  '/api/(.*)',
  '/sitemap.xml',
  '/robots.txt',
  '/favicon.ico',
  '/master(.*)',
  '/support(.*)',
  '/privacy(.*)',
  '/terms(.*)',
  '/refund(.*)',
]);

export default clerkMiddleware(async (auth, req) => {
  if (!isPublicRoute(req)) {
    await auth.protect(); // Fixed for Clerk v5/v6
  }
});

export const config = { matcher: ["/((?!_next|[^?]*\\.(?:html?|css|js|jpg|png|svg|ico|woff|woff2|ttf|eot)).*)"] };
