# Supabase Setup Instructions

## Step 1: Get Your Supabase Credentials

1. Go to your Supabase project dashboard (https://supabase.com/dashboard)
2. Select your project or create a new one
3. Navigate to **Settings** → **API**
4. Copy the following:
   - **Project URL** (e.g., `https://xxxxx.supabase.co`)
   - **anon/public key** (for `SUPABASE_KEY`)
   - **service_role key** (for `SUPABASE_SERVICE_ROLE_KEY` - keep this secret!)

## Step 2: Update Backend .env File

Add these to your `backend/.env` file (replace with your actual values):

```env
SUPABASE_URL=https://your-project-id.supabase.co
SUPABASE_KEY=your_anon_key_here
SUPABASE_SERVICE_ROLE_KEY=your_service_role_key_here
```

## Step 3: Create Database Table

1. In Supabase dashboard, go to **SQL Editor**
2. Click **New Query**
3. Copy and paste the contents of `backend/migrations/001_create_evaluations_table.sql`
4. Click **Run** to execute the migration

This will create:
- `evaluations` table with proper schema
- Indexes for performance
- Row Level Security (RLS) policies to ensure users can only access their own data

## Step 4: Verify Setup

After running the migration, verify:

1. Go to **Table Editor** in Supabase dashboard
2. You should see the `evaluations` table
3. Check that RLS is enabled (should show a shield icon)

## Step 5: Configure Authentication

1. Go to **Authentication** → **Providers** in Supabase dashboard
2. Ensure **Email** provider is enabled
3. Configure email settings if needed (for email confirmation - optional for development)

## Troubleshooting

If you encounter connection timeout issues:
- Check if your Supabase project is paused (free tier projects pause after inactivity)
- Restore the project if paused
- Verify network connectivity
- Try running the SQL migration directly in the dashboard instead of via MCP

