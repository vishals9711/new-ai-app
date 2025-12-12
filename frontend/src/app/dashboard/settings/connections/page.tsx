"use client";

import { useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import DashboardLayout from "@/components/layout/dashboard-layout";

interface ProviderInfo {
  name: string;
  display_name: string;
  description: string;
  scopes: string[];
  is_connected: boolean;
  username: string | null;
}

interface ConnectionsResponse {
  providers: ProviderInfo[];
}

export default function ConnectionsPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [connecting, setConnecting] = useState<string | null>(null);

  useEffect(() => {
    loadConnections();
    
    // Check for OAuth callback results
    const successParam = searchParams.get("success");
    const errorParam = searchParams.get("error");
    const providerParam = searchParams.get("provider");
    
    if (successParam === "true" && providerParam) {
      setSuccess(`${providerParam.charAt(0).toUpperCase() + providerParam.slice(1)} connected successfully!`);
      // Clear success message after 5 seconds
      setTimeout(() => setSuccess(""), 5000);
      // Remove query params from URL
      router.replace("/dashboard/settings/connections");
    } else if (errorParam) {
      setError(errorParam === "auth_failed" 
        ? "Authentication failed. Please try again." 
        : "An error occurred during authentication.");
      // Clear error message after 5 seconds
      setTimeout(() => setError(""), 5000);
      // Remove query params from URL
      router.replace("/dashboard/settings/connections");
    }
  }, [searchParams, router]);

  const loadConnections = async () => {
    try {
      setLoading(true);
      const data: ConnectionsResponse = await api.get("/api/connections/providers");
      setProviders(data.providers);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.push("/login");
      } else {
        setError("Failed to load connections");
      }
    } finally {
      setLoading(false);
    }
  };

  const handleConnect = async (providerName: string) => {
    setConnecting(providerName);
    setError("");
    
    try {
      const response = await api.get(`/api/connections/${providerName}/authorize`);
      
      if (response.authorize_url) {
        // Store state in sessionStorage for verification
        if (response.state) {
          sessionStorage.setItem(`oauth_state_${providerName}`, response.state);
        }
        
        // Redirect to OAuth provider
        window.location.href = response.authorize_url;
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError(`Failed to initiate ${providerName} connection`);
      }
      setConnecting(null);
    }
  };

  const handleDisconnect = async (providerName: string) => {
    if (!confirm(`Are you sure you want to disconnect ${providerName}?`)) {
      return;
    }

    try {
      await api.delete(`/api/connections/${providerName}`);
      await loadConnections(); // Reload connections
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError(`Failed to disconnect ${providerName}`);
      }
    }
  };

  if (loading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-gray-900"></div>
      </div>
    );
  }

  return (
    <DashboardLayout>
      <div className="max-w-4xl mx-auto">
        <div className="bg-white shadow rounded-lg">
          <div className="px-6 py-5 border-b border-gray-200">
            <h1 className="text-2xl font-bold text-gray-900">OAuth Connections</h1>
            <p className="mt-1 text-sm text-gray-500">
              Connect your accounts to enable repository indexing and other features
            </p>
          </div>

          <div className="px-6 py-5">
            {success && (
              <div className="mb-4 p-3 rounded-md bg-green-50 text-green-700 text-sm">
                {success}
              </div>
            )}
            
            {error && (
              <div className="mb-4 p-3 rounded-md bg-red-50 text-red-700 text-sm">
                {error}
              </div>
            )}

            <div className="space-y-4">
              {providers.map((provider) => (
                <div
                  key={provider.name}
                  className="border border-gray-200 rounded-lg p-6 hover:border-gray-300 transition-colors"
                >
                  <div className="flex items-start justify-between">
                    <div className="flex-1">
                      <div className="flex items-center gap-3">
                        {provider.name === "github" && (
                          <svg className="w-8 h-8" fill="currentColor" viewBox="0 0 24 24">
                            <path fillRule="evenodd" d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.531 1.032 1.531 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0112 6.844c.85.004 1.705.115 2.504.337 1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.019 10.019 0 0022 12.017C22 6.484 17.522 2 12 2z" clipRule="evenodd" />
                          </svg>
                        )}
                        <div>
                          <h3 className="text-lg font-semibold text-gray-900">
                            {provider.display_name}
                          </h3>
                          <p className="text-sm text-gray-500 mt-1">
                            {provider.description}
                          </p>
                        </div>
                      </div>

                      {provider.is_connected && (
                        <div className="mt-4 flex items-center gap-2">
                          <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-green-100 text-green-800">
                            Connected
                          </span>
                          {provider.username && (
                            <span className="text-sm text-gray-600">
                              as @{provider.username}
                            </span>
                          )}
                        </div>
                      )}

                      {provider.scopes && provider.scopes.length > 0 && (
                        <div className="mt-3">
                          <p className="text-xs text-gray-500 mb-1">Required permissions:</p>
                          <div className="flex flex-wrap gap-1">
                            {provider.scopes.map((scope) => (
                              <span
                                key={scope}
                                className="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-gray-100 text-gray-700"
                              >
                                {scope}
                              </span>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>

                    <div className="ml-4">
                      {provider.is_connected ? (
                        <button
                          onClick={() => handleDisconnect(provider.name)}
                          className="px-4 py-2 text-sm font-medium text-red-700 bg-white border border-red-300 rounded-md hover:bg-red-50 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-red-500"
                        >
                          Disconnect
                        </button>
                      ) : (
                        <button
                          onClick={() => handleConnect(provider.name)}
                          disabled={connecting === provider.name}
                          className="px-4 py-2 text-sm font-medium text-white bg-gray-900 rounded-md hover:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-gray-500 disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          {connecting === provider.name ? "Connecting..." : "Connect"}
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              ))}
            </div>

            {providers.length === 0 && (
              <div className="text-center py-12">
                <p className="text-gray-500">No OAuth providers available</p>
              </div>
            )}
          </div>
        </div>
      </div>
    </DashboardLayout>
  );
}
