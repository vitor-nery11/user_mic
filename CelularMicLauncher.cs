using System;
using System.Diagnostics;
using System.IO;
using System.Net.Sockets;
using System.Threading;

namespace CelularMicLauncher
{
    internal static class Program
    {
        private const int ServerPort = 8443;
        private const string DashboardUrl = "https://127.0.0.1:8443/pc";

        private static bool IsPortOpen(int port)
        {
            try
            {
                using (var client = new TcpClient())
                {
                    var result = client.BeginConnect("127.0.0.1", port, null, null);
                    bool connected = result.AsyncWaitHandle.WaitOne(TimeSpan.FromMilliseconds(250));
                    if (!connected)
                    {
                        return false;
                    }
                    client.EndConnect(result);
                    return true;
                }
            }
            catch
            {
                return false;
            }
        }

        private static void OpenDashboard()
        {
            try
            {
                Process.Start(new ProcessStartInfo
                {
                    FileName = DashboardUrl,
                    UseShellExecute = true
                });
            }
            catch (Exception ex)
            {
                Console.WriteLine("Nao foi possivel abrir o navegador automaticamente: " + ex.Message);
                Console.WriteLine("Acesse manualmente: " + DashboardUrl);
            }
        }

        private static int Main(string[] args)
        {
            Console.Title = "Celular Mic";

            if (IsPortOpen(ServerPort))
            {
                Console.WriteLine("O servidor Celular Mic ja esta rodando na porta " + ServerPort + ".");
                Console.WriteLine("Abrindo painel: " + DashboardUrl);
                OpenDashboard();
                return 0;
            }

            string rootDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
            string backendDir = Path.Combine(rootDir, "backend");
            string pythonExe = Path.Combine(backendDir, ".venv", "Scripts", "python.exe");

            if (!File.Exists(pythonExe))
            {
                Console.WriteLine("Erro: ambiente Python nao encontrado em:");
                Console.WriteLine("  " + pythonExe);
                Console.WriteLine("Execute start.bat uma vez para criar o ambiente virtual.");
                Console.WriteLine("Pressione Enter para sair...");
                Console.ReadLine();
                return 1;
            }

            var startInfo = new ProcessStartInfo
            {
                FileName = pythonExe,
                Arguments = "-u -m celular_mic.main" + (args.Length > 0 ? " " + string.Join(" ", args) : ""),
                WorkingDirectory = backendDir,
                UseShellExecute = false
            };
            startInfo.EnvironmentVariables["PYTHONPATH"] = "src";

            var proc = new Process { StartInfo = startInfo };

            Console.CancelKeyPress += (sender, e) =>
            {
                e.Cancel = true;
                try
                {
                    if (!proc.HasExited)
                    {
                        proc.Kill();
                    }
                }
                catch
                {
                }
            };

            try
            {
                proc.Start();
            }
            catch (Exception ex)
            {
                Console.WriteLine("Erro ao iniciar o servidor: " + ex.Message);
                Console.WriteLine("Pressione Enter para sair...");
                Console.ReadLine();
                return 1;
            }

            var opener = new Thread(() =>
            {
                for (int i = 0; i < 40; i++)
                {
                    if (proc.HasExited)
                    {
                        return;
                    }
                    if (IsPortOpen(ServerPort))
                    {
                        OpenDashboard();
                        return;
                    }
                    Thread.Sleep(250);
                }
            })
            {
                IsBackground = true
            };
            opener.Start();

            proc.WaitForExit();
            if (proc.ExitCode != 0)
            {
                Console.WriteLine();
                Console.WriteLine("O servidor encerrou com codigo " + proc.ExitCode + ". Pressione Enter para sair...");
                Console.ReadLine();
            }
            return proc.ExitCode;
        }
    }
}
