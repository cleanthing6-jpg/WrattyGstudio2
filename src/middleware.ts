import { clerkMiddleware, createRouteMatcher } from "@clerk/nextjs/server";

// These are the exact URLs Googlebot was trying to index
const isPublicRoute = createRouteMatcher([
  '/', 
  '/studio(.*)', 
  '/developers(.*)', 
  '/why-adaptive(.*)',
  '/pricing(.*)',
  '/sign-in(.*)',
  '/sign-up(.*)',
  '/api/(.*)' // Let API routes pass through
]);

export default clerkMiddleware((auth, req) => {
  // If the route is NOT public, enforce login
  if (!isPublicRoute(req)) {
    auth().protect();
  }
});

export const config = { matcher: ["/((?!_next|[^?]*\\.(?:html?|css|js|jpg|png|svg|ico|woff|woff2|ttf|eot)).*)"] };
