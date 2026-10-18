"""Design snippet library for Blockhost CLI (Tiaga).

Shared UI component patterns matching Blockhost Studio's Anti-Frankenstein
Design Contract (semantic Tailwind tokens, unified geometric radii, Lucide icons).
"""

from __future__ import annotations
from typing import Dict, List, Optional
LAYOUT_SIDEBAR_DASHBOARD = '''import React, { useState } from 'react';
import { 
  LayoutDashboard, 
  Users, 
  BarChart3, 
  Settings, 
  Bell, 
  Search, 
  Menu, 
  X, 
  ChevronRight,
  LogOut,
  Sparkles
} from 'lucide-react';

interface SidebarLayoutProps {
  appName?: string;
  activeTab: string;
  onTabChange: (tab: string) => void;
  children: React.ReactNode;
}

export function SidebarLayout({
  appName = "Workspace",
  activeTab,
  onTabChange,
  children
}: SidebarLayoutProps) {
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);

  const navItems = [
    { id: 'overview', label: 'Overview', icon: LayoutDashboard },
    { id: 'analytics', label: 'Analytics', icon: BarChart3 },
    { id: 'customers', label: 'Customers', icon: Users },
    { id: 'settings', label: 'Settings', icon: Settings },
  ];

  return (
    <div className="min-h-screen bg-background text-foreground flex">
      {/* Mobile Backdrop */}
      {isMobileMenuOpen && (
        <div 
          onClick={() => setIsMobileMenuOpen(false)}
          className="fixed inset-0 bg-black/60 backdrop-blur-sm z-40 md:hidden"
        />
      )}

      {/* Sidebar Navigation */}
      <aside className={`
        fixed md:sticky top-0 h-screen w-64 bg-card border-r border-border z-50 flex flex-col transition-transform duration-200
        ${isMobileMenuOpen ? 'translate-x-0' : '-translate-x-full md:translate-x-0'}
      `}>
        {/* Brand Header */}
        <div className="h-16 px-6 border-b border-border flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-xl bg-primary/10 border border-primary/20 flex items-center justify-center text-primary">
              <Sparkles className="w-4 h-4 fill-current" />
            </div>
            <span className="font-bold tracking-tight text-foreground text-sm truncate">{appName}</span>
          </div>
          <button 
            onClick={() => setIsMobileMenuOpen(false)}
            className="md:hidden text-muted-foreground hover:text-foreground p-1"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Navigation Links */}
        <nav className="flex-1 px-3 py-4 space-y-1 overflow-y-auto">
          {navItems.map((item) => {
            const Icon = item.icon;
            const isActive = activeTab === item.id;
            return (
              <button
                key={item.id}
                onClick={() => {
                  onTabChange(item.id);
                  setIsMobileMenuOpen(false);
                }}
                className={`
                  w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-xs font-medium transition-all text-left
                  ${isActive 
                    ? 'bg-primary/10 text-primary font-semibold border border-primary/20 shadow-sm' 
                    : 'text-muted-foreground hover:bg-muted/50 hover:text-foreground'}
                `}
              >
                <Icon className={`w-4 h-4 ${isActive ? 'text-primary' : 'text-muted-foreground'}`} />
                <span className="flex-1 truncate">{item.label}</span>
                {isActive && <ChevronRight className="w-3.5 h-3.5 text-primary" />}
              </button>
            );
          })}
        </nav>

        {/* User Footer */}
        <div className="p-4 border-t border-border">
          <div className="flex items-center gap-3 p-2 rounded-xl bg-muted/30 border border-border/50">
            <div className="w-8 h-8 rounded-full bg-gradient-to-tr from-primary to-accent flex items-center justify-center text-white text-xs font-bold">
              U
            </div>
            <div className="flex-1 min-w-0">
              <p className="text-xs font-semibold text-foreground truncate">Admin Account</p>
              <p className="text-[10px] text-muted-foreground truncate">admin@company.com</p>
            </div>
          </div>
        </div>
      </aside>

      {/* Main Content Viewport */}
      <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
        {/* Top Header */}
        <header className="h-16 border-b border-border bg-card/50 backdrop-blur-md px-6 flex items-center justify-between gap-4 sticky top-0 z-30">
          <div className="flex items-center gap-3 flex-1 max-w-md">
            <button 
              onClick={() => setIsMobileMenuOpen(true)}
              className="md:hidden p-2 rounded-lg text-muted-foreground hover:bg-muted"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="relative w-full">
              <Search className="w-4 h-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                placeholder="Search anything..."
                className="w-full pl-9 pr-4 py-1.5 rounded-xl bg-background border border-border text-xs focus:outline-none focus:ring-1 focus:ring-primary text-foreground"
              />
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button className="p-2 rounded-xl border border-border text-muted-foreground hover:text-foreground hover:bg-muted relative">
              <Bell className="w-4 h-4" />
              <span className="w-2 h-2 rounded-full bg-primary absolute top-1.5 right-1.5" />
            </button>
          </div>
        </header>

        {/* Content Body */}
        <main className="flex-1 p-6 md:p-8 max-w-7xl w-full mx-auto space-y-6 overflow-y-auto">
          {children}
        </main>
      </div>
    </div>
  );
}
'''

HERO_SAAS_GLOW = '''import React from 'react';
import { ArrowRight, Sparkles, CheckCircle2 } from 'lucide-react';

interface HeroProps {
  badgeText?: string;
  titlePart1?: string;
  titleGradient?: string;
  description?: string;
  onPrimaryClick?: () => void;
  onSecondaryClick?: () => void;
}

export function HeroSaasGlow({
  badgeText = "Next-Generation AI Platform",
  titlePart1 = "Scale Your Operations With",
  titleGradient = "Intelligent Workflows",
  description = "Automate tedious manual processes, analyze real-time metrics, and empower your team with generative tools designed for high-velocity teams.",
  onPrimaryClick,
  onSecondaryClick,
}: HeroProps) {
  return (
    <section className="relative overflow-hidden pt-12 pb-20 md:pt-20 md:pb-28 text-center px-4">
      {/* Background Radial Glow */}
      <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[600px] h-[350px] bg-primary/15 blur-[120px] rounded-full pointer-events-none -z-10" />

      <div className="max-w-4xl mx-auto space-y-6">
        {/* Highlight Badge */}
        <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full text-xs font-semibold bg-primary/10 text-primary border border-primary/20 shadow-sm animate-in fade-in">
          <Sparkles className="w-3.5 h-3.5 fill-current" />
          <span>{badgeText}</span>
        </div>

        {/* Headline */}
        <h1 className="text-4xl sm:text-6xl lg:text-7xl font-extrabold tracking-tight text-foreground leading-[1.1]">
          {titlePart1} <br />
          <span className="bg-gradient-to-r from-primary via-emerald-400 to-teal-300 bg-clip-text text-transparent">
            {titleGradient}
          </span>
        </h1>

        {/* Subtitle */}
        <p className="text-base sm:text-lg text-muted-foreground max-w-2xl mx-auto leading-relaxed">
          {description}
        </p>

        {/* Call to Actions */}
        <div className="pt-4 flex flex-col sm:flex-row items-center justify-center gap-3">
          <button
            onClick={onPrimaryClick}
            className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-6 py-3 rounded-xl bg-primary text-primary-foreground font-semibold text-sm hover:opacity-95 shadow-lg shadow-primary/20 transition-all cursor-pointer hover:scale-[1.02] active:scale-[0.98]"
          >
            <span>Get Started Free</span>
            <ArrowRight className="w-4 h-4" />
          </button>
          <button
            onClick={onSecondaryClick}
            className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-6 py-3 rounded-xl bg-card border border-border text-foreground font-semibold text-sm hover:bg-muted transition-all cursor-pointer"
          >
            <span>Live Demonstration</span>
          </button>
        </div>

        {/* Feature Badges */}
        <div className="pt-8 flex flex-wrap items-center justify-center gap-6 text-xs text-muted-foreground">
          <div className="flex items-center gap-1.5">
            <CheckCircle2 className="w-4 h-4 text-primary" />
            <span>No credit card required</span>
          </div>
          <div className="flex items-center gap-1.5">
            <CheckCircle2 className="w-4 h-4 text-primary" />
            <span>Instant 1-click deploy</span>
          </div>
          <div className="flex items-center gap-1.5">
            <CheckCircle2 className="w-4 h-4 text-primary" />
            <span>Enterprise-grade security</span>
          </div>
        </div>
      </div>
    </section>
  );
}
'''

DATA_TABLE_SEARCH_FILTER = '''import React, { useState } from 'react';
import { Search, Filter, MoreHorizontal, ArrowUpDown, ChevronLeft, ChevronRight, CheckCircle2, Clock, AlertCircle } from 'lucide-react';

interface RowItem {
  id: string;
  name: string;
  email: string;
  role: string;
  status: 'active' | 'pending' | 'suspended';
  createdDate: string;
  amount: string;
}

export function DataTableSearchFilter() {
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | 'active' | 'pending' | 'suspended'>('all');

  const rawRows: RowItem[] = [
    { id: 'ORD-101', name: 'Sophia Chen', email: 'sophia@example.com', role: 'Enterprise Plan', status: 'active', createdDate: '2026-09-12', amount: '$1,200.00' },
    { id: 'ORD-102', name: 'Marcus Vance', email: 'marcus@vance.io', role: 'Pro License', status: 'pending', createdDate: '2026-09-15', amount: '$240.00' },
    { id: 'ORD-103', name: 'Elena Rostova', email: 'elena@rostova.dev', role: 'Team Tier', status: 'active', createdDate: '2026-09-18', amount: '$490.00' },
    { id: 'ORD-104', name: 'Devon Miles', email: 'devon@miles.co', role: 'Starter License', status: 'suspended', createdDate: '2026-09-22', amount: '$49.00' },
    { id: 'ORD-105', name: 'Liam Gallagher', email: 'liam@gallagher.net', role: 'Enterprise Plan', status: 'active', createdDate: '2026-09-24', amount: '$2,400.00' },
  ];

  const filtered = rawRows.filter((r) => {
    const matchesSearch = r.name.toLowerCase().includes(search.toLowerCase()) || 
                          r.email.toLowerCase().includes(search.toLowerCase()) ||
                          r.id.toLowerCase().includes(search.toLowerCase());
    const matchesStatus = statusFilter === 'all' || r.status === statusFilter;
    return matchesSearch && matchesStatus;
  });

  const renderBadge = (status: RowItem['status']) => {
    switch (status) {
      case 'active':
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
            <CheckCircle2 className="w-3 h-3" />
            Active
          </span>
        );
      case 'pending':
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-amber-500/10 text-amber-400 border border-amber-500/20">
            <Clock className="w-3 h-3" />
            Pending
          </span>
        );
      case 'suspended':
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-rose-500/10 text-rose-400 border border-rose-500/20">
            <AlertCircle className="w-3 h-3" />
            Suspended
          </span>
        );
    }
  };

  return (
    <div className="rounded-2xl bg-card border border-border shadow-sm overflow-hidden flex flex-col">
      {/* Table Action Controls */}
      <div className="p-4 md:p-6 border-b border-border flex flex-col sm:flex-row items-center justify-between gap-4">
        <div className="relative w-full sm:w-72">
          <Search className="w-4 h-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search by name, email or ID..."
            className="w-full pl-9 pr-4 py-2 rounded-xl bg-background border border-border text-xs text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary"
          />
        </div>

        <div className="flex items-center gap-2 w-full sm:w-auto justify-end">
          <div className="flex items-center gap-1 bg-background p-1 rounded-xl border border-border">
            {(['all', 'active', 'pending', 'suspended'] as const).map((s) => (
              <button
                key={s}
                onClick={() => setStatusFilter(s)}
                className={`px-3 py-1 rounded-lg text-xs font-medium capitalize transition-all ${
                  statusFilter === s ? 'bg-primary/10 text-primary font-semibold' : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                {s}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Table Grid */}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="bg-muted/40 text-muted-foreground border-b border-border select-none">
            <tr>
              <th className="py-3.5 px-6 font-semibold">Customer</th>
              <th className="py-3.5 px-6 font-semibold">Tier / Plan</th>
              <th className="py-3.5 px-6 font-semibold">Status</th>
              <th className="py-3.5 px-6 font-semibold">Amount</th>
              <th className="py-3.5 px-6 font-semibold text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border/60">
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={5} className="py-8 text-center text-muted-foreground">
                  No records match your search filter.
                </td>
              </tr>
            ) : (
              filtered.map((row) => (
                <tr key={row.id} className="hover:bg-muted/20 transition-colors">
                  <td className="py-4 px-6">
                    <div className="font-semibold text-foreground">{row.name}</div>
                    <div className="text-[11px] text-muted-foreground font-mono">{row.email}</div>
                  </td>
                  <td className="py-4 px-6 text-foreground font-medium">{row.role}</td>
                  <td className="py-4 px-6">{renderBadge(row.status)}</td>
                  <td className="py-4 px-6 font-mono font-semibold text-foreground">{row.amount}</td>
                  <td className="py-4 px-6 text-right">
                    <button className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-muted">
                      <MoreHorizontal className="w-4 h-4" />
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Footer Pagination */}
      <div className="p-4 border-t border-border bg-card/60 flex items-center justify-between text-xs text-muted-foreground">
        <span>Showing {filtered.length} of {rawRows.length} entries</span>
        <div className="flex items-center gap-1.5">
          <button className="p-1.5 rounded-lg border border-border hover:bg-muted disabled:opacity-40" disabled>
            <ChevronLeft className="w-3.5 h-3.5" />
          </button>
          <span className="px-2 font-mono text-foreground font-semibold">1</span>
          <button className="p-1.5 rounded-lg border border-border hover:bg-muted disabled:opacity-40" disabled>
            <ChevronRight className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
    </div>
  );
}
'''

PRICING_3_TIER_TOGGLE = '''import React, { useState } from 'react';
import { Check, Sparkles, ArrowRight } from 'lucide-react';

export function Pricing3Tier() {
  const [isAnnual, setIsAnnual] = useState(true);

  const tiers = [
    {
      name: 'Starter',
      price: isAnnual ? '$19' : '$24',
      period: '/month',
      desc: 'Ideal for solo developers, founders, and prototype experiments.',
      features: ['Up to 5 live projects', 'Standard database storage (2GB)', 'Community support', 'Subdomain deployment'],
      isPopular: false,
      ctaText: 'Start Starter Trial',
    },
    {
      name: 'Pro Platform',
      price: isAnnual ? '$49' : '$59',
      period: '/month',
      desc: 'Everything you need to launch and scale production web services.',
      features: ['Unlimited live projects', '10GB High-Performance SQLite/Postgres', 'Custom domain binding with Auto-SSL', 'Priority support & auto-healing', 'Zero-downtime rolling deploys'],
      isPopular: true,
      ctaText: 'Get Started with Pro',
    },
    {
      name: 'Enterprise',
      price: isAnnual ? '$199' : '$249',
      period: '/month',
      desc: 'Dedicated infrastructure, custom SLAs, and multi-tenant security.',
      features: ['Dedicated compute nodes', 'Unlimited database clusters', '99.99% uptime guarantee', 'Dedicated account engineer', 'Custom VPC & IP allowlisting'],
      isPopular: false,
      ctaText: 'Contact Solutions',
    },
  ];

  return (
    <section className="py-12 px-4 max-w-6xl mx-auto space-y-10">
      {/* Header & Toggle */}
      <div className="text-center space-y-4 max-w-2xl mx-auto">
        <h2 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-foreground">
          Predictable, Transparent Pricing
        </h2>
        <p className="text-sm text-muted-foreground">
          Start for free, scale effortlessly. No surprise bandwidth fees or per-seat penalties.
        </p>

        {/* Monthly / Annual Toggle */}
        <div className="pt-2 inline-flex items-center gap-3 p-1 rounded-xl bg-card border border-border">
          <button
            onClick={() => setIsAnnual(false)}
            className={`px-4 py-1.5 rounded-lg text-xs font-semibold transition-all ${
              !isAnnual ? 'bg-primary text-primary-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground'
            }`}
          >
            Monthly
          </button>
          <button
            onClick={() => setIsAnnual(true)}
            className={`px-4 py-1.5 rounded-lg text-xs font-semibold transition-all flex items-center gap-1.5 ${
              isAnnual ? 'bg-primary text-primary-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground'
            }`}
          >
            <span>Annual</span>
            <span className="text-[10px] bg-emerald-500/20 text-emerald-300 px-1.5 py-0.2 rounded-full font-bold">Save 20%</span>
          </button>
        </div>
      </div>

      {/* Cards Grid */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-6 items-stretch">
        {tiers.map((tier) => (
          <div
            key={tier.name}
            className={`
              rounded-2xl p-6 sm:p-8 flex flex-col justify-between transition-all relative
              ${tier.isPopular 
                ? 'bg-card border-2 border-primary shadow-xl shadow-primary/10 scale-[1.02] z-10' 
                : 'bg-card/70 border border-border hover:border-border/80'}
            `}
          >
            {tier.isPopular && (
              <div className="absolute -top-3 left-1/2 -translate-x-1/2 px-3 py-1 rounded-full bg-primary text-primary-foreground text-[10px] font-bold uppercase tracking-wider shadow-sm flex items-center gap-1">
                <Sparkles className="w-3 h-3 fill-current" />
                <span>Most Popular</span>
              </div>
            )}

            <div className="space-y-4">
              <div>
                <h3 className="text-lg font-bold text-foreground">{tier.name}</h3>
                <p className="text-xs text-muted-foreground mt-1 min-h-[32px]">{tier.desc}</p>
              </div>

              <div className="flex items-baseline gap-1 font-mono">
                <span className="text-4xl font-extrabold text-foreground">{tier.price}</span>
                <span className="text-xs text-muted-foreground">{tier.period}</span>
              </div>

              <div className="pt-4 border-t border-border/80 space-y-2.5">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Features included:</p>
                {tier.features.map((feat) => (
                  <div key={feat} className="flex items-center gap-2 text-xs text-foreground/90">
                    <Check className="w-3.5 h-3.5 text-primary shrink-0" />
                    <span>{feat}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="pt-6 mt-6 border-t border-border/40">
              <button
                className={`
                  w-full py-2.5 rounded-xl font-semibold text-xs flex items-center justify-center gap-2 transition-all cursor-pointer
                  ${tier.isPopular 
                    ? 'bg-primary text-primary-foreground hover:opacity-95 shadow-md shadow-primary/20' 
                    : 'bg-muted text-foreground hover:bg-muted/80'}
                `}
              >
                <span>{tier.ctaText}</span>
                <ArrowRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
'''

FORM_AUTH_CARD = '''import React, { useState } from 'react';
import { Mail, Lock, ArrowRight, Sparkles, Eye, EyeOff } from 'lucide-react';

export function AuthCard() {
  const [isSignUp, setIsSignUp] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    alert(`Authenticating ${email}...`);
  };

  return (
    <div className="min-h-screen bg-background flex items-center justify-center p-4">
      <div className="w-full max-w-md rounded-2xl bg-card border border-border p-8 shadow-2xl space-y-6">
        {/* Brand Header */}
        <div className="text-center space-y-2">
          <div className="w-10 h-10 rounded-2xl bg-primary/10 border border-primary/20 flex items-center justify-center text-primary mx-auto">
            <Sparkles className="w-5 h-5 fill-current" />
          </div>
          <h2 className="text-2xl font-bold tracking-tight text-foreground">
            {isSignUp ? 'Create your account' : 'Welcome back'}
          </h2>
          <p className="text-xs text-muted-foreground">
            {isSignUp ? 'Get started with your free developer workspace.' : 'Enter your credentials to continue.'}
          </p>
        </div>

        {/* Form Body */}
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-foreground">Email Address</label>
            <div className="relative">
              <Mail className="w-4 h-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@company.com"
                className="w-full pl-9 pr-4 py-2 rounded-xl bg-background border border-border text-xs text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary"
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="text-xs font-medium text-foreground">Password</label>
              {!isSignUp && (
                <a href="#forgot" className="text-[11px] text-primary hover:underline">Forgot password?</a>
              )}
            </div>
            <div className="relative">
              <Lock className="w-4 h-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type={showPassword ? 'text' : 'password'}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••••••"
                className="w-full pl-9 pr-10 py-2 rounded-xl bg-background border border-border text-xs text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary"
              />
              <button
                type="button"
                onClick={() => setShowPassword(!showPassword)}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
              >
                {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
          </div>

          <button
            type="submit"
            className="w-full py-2.5 rounded-xl bg-primary text-primary-foreground font-semibold text-xs hover:opacity-95 shadow-md shadow-primary/20 transition-all flex items-center justify-center gap-2 cursor-pointer"
          >
            <span>{isSignUp ? 'Create Free Account' : 'Sign In'}</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </form>

        {/* Toggle Mode */}
        <div className="text-center text-xs text-muted-foreground pt-2">
          {isSignUp ? (
            <span>Already have an account? <button onClick={() => setIsSignUp(false)} className="text-primary font-semibold hover:underline">Sign In</button></span>
          ) : (
            <span>Don't have an account? <button onClick={() => setIsSignUp(true)} className="text-primary font-semibold hover:underline">Sign Up</button></span>
          )}
        </div>
      </div>
    </div>
  );
}
'''

METRICS_STATS_4_CARD_TREND = '''import React from 'react';
import { TrendingUp, TrendingDown, Users, DollarSign, Activity, ShoppingCart } from 'lucide-react';

interface MetricItem {
  id: string;
  label: string;
  value: string;
  trend: string;
  isPositive: boolean;
  period?: string;
  iconName?: 'dollar' | 'users' | 'activity' | 'cart';
}

interface StatsGridProps {
  metrics?: MetricItem[];
}

export function StatsGrid({ metrics }: StatsGridProps) {
  const defaultMetrics: MetricItem[] = [
    { id: '1', label: 'Monthly Recurring Revenue', value: '$48,290', trend: '+14.2%', isPositive: true, iconName: 'dollar' },
    { id: '2', label: 'Active Subscribers', value: '2,420', trend: '+8.1%', isPositive: true, iconName: 'users' },
    { id: '3', label: 'Average Order Value', value: '$124.50', trend: '-2.3%', isPositive: false, iconName: 'cart' },
    { id: '4', label: 'System Health & Uptime', value: '99.98%', trend: '+0.04%', isPositive: true, iconName: 'activity' },
  ];

  const items = metrics || defaultMetrics;

  const renderIcon = (name?: string) => {
    switch (name) {
      case 'dollar': return <DollarSign className="w-4 h-4 text-primary" />;
      case 'users': return <Users className="w-4 h-4 text-primary" />;
      case 'cart': return <ShoppingCart className="w-4 h-4 text-primary" />;
      default: return <Activity className="w-4 h-4 text-primary" />;
    }
  };

  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 md:gap-6">
      {items.map((m) => (
        <div 
          key={m.id}
          className="rounded-2xl p-5 bg-card border border-border shadow-sm hover:border-border/80 transition-all flex flex-col justify-between space-y-4"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-muted-foreground truncate">{m.label}</span>
            <div className="w-8 h-8 rounded-xl bg-primary/10 border border-primary/20 flex items-center justify-center">
              {renderIcon(m.iconName)}
            </div>
          </div>

          <div>
            <div className="text-2xl sm:text-3xl font-extrabold tracking-tight text-foreground font-mono">
              {m.value}
            </div>
            <div className="flex items-center gap-1.5 mt-2">
              <span className={`
                inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-0.5 rounded-full
                ${m.isPositive 
                  ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20' 
                  : 'bg-rose-500/10 text-rose-400 border border-rose-500/20'}
              `}>
                {m.isPositive ? <TrendingUp className="w-3 h-3" /> : <TrendingDown className="w-3 h-3" />}
                {m.trend}
              </span>
              <span className="text-[11px] text-muted-foreground">{m.period || 'vs last month'}</span>
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}
'''


UI_SNIPPETS: Dict[str, Dict[str, str]] = {
    "layout": {
        "sidebar_dashboard": LAYOUT_SIDEBAR_DASHBOARD,
    },
    "hero": {
        "hero_saas_glow": HERO_SAAS_GLOW,
    },
    "metrics": {
        "stats_4_card_trend": METRICS_STATS_4_CARD_TREND,
    },
    "table": {
        "data_table_search_filter": DATA_TABLE_SEARCH_FILTER,
    },
    "pricing": {
        "pricing_3_tier_toggle": PRICING_3_TIER_TOGGLE,
    },
    "form": {
        "auth_card": FORM_AUTH_CARD,
    },
}


def get_design_snippet(category: str, key: str) -> Optional[str]:
    """Retrieve code skeleton for a given design category and key."""
    cat = UI_SNIPPETS.get(category.lower())
    if not cat:
        return None
    return cat.get(key.lower())


def list_available_categories() -> List[str]:
    """List registered snippet categories."""
    return list(UI_SNIPPETS.keys())
