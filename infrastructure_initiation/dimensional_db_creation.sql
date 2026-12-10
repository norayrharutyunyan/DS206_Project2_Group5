/*
    DS 206 - Group Project 2 - Group 5
    File: infrastructure_initiation/dimensional_db_creation.sql
    Purpose: Create the empty ORDER_DDS database.
    Safe to re-run: the database is only created if it does not exist yet.
*/

USE master;
GO

IF DB_ID(N'ORDER_DDS') IS NULL
BEGIN
    CREATE DATABASE ORDER_DDS;
END;
GO
