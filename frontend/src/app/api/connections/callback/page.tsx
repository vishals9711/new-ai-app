"use client";

import { useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";

export default function OAuthCallbackPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [status, setStatus] = useState<"loading" | "success" | "error">("loading");
  const [message, setMessage] = useState("Processing...");

  useEffect(() => {
    const error = searchParams.get("error");
    const provider = searchParams.get("provider");

    if (error) {
      setStatus("error");
      setMessage(error === "auth_failed" 
        ? "Authentication failed. Please try again." 
        : "An error occurred during authentication.");
      
      // Redirect to connections page after 3 seconds
      setTimeout(() => {
        router.push("/dashboard/settings/connections");
      }, 3000);
    } else {
      setStatus("success");
      setMessage(`${provider ? provider.charAt(0).toUpperCase() + provider.slice(1) : "OAuth"} connection successful!`);
      
      // Redirect to connections page after 2 seconds
      setTimeout(() => {
        router.push("/dashboard/settings/connections");
      }, 2000);
    }
  }, [searchParams, router]);

  return (
    <main className="min-h-screen bg-gray-50 flex items-center justify-center px-4">
      <div className="w-full max-w-md">
        <div className="bg-white rounded-lg shadow-md p-8 text-center">
          {status === "loading" && (
            <div className="space-y-4">
              <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-gray-900 mx-auto"></div>
              <p className="text-gray-600">{message}</p>
            </div>
          )}
          
          {status === "success" && (
            <div className="space-y-4">
              <div className="mx-auto flex items-center justify-center h-12 w-12 rounded-full bg-green-100">
                <svg className="h-6 w-6 text-green-600" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                </svg>
              </div>
              <p className="text-gray-900 font-medium">{message}</p>
              <p className="text-sm text-gray-500">Redirecting to connections page...</p>
            </div>
          )}
          
          {status === "error" && (
            <div className="space-y-4">
              <div className="mx-auto flex items-center justify-center h-12 w-12 rounded-full bg-red-100">
                <svg className="h-6 w-6 text-red-600" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                </svg>
              </div>
              <p className="text-gray-900 font-medium">{message}</p>
              <p className="text-sm text-gray-500">Redirecting to connections page...</p>
            </div>
          )}
        </div>
      </div>
    </main>
  );
}
